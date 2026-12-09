"""Exercise the real owner SEO HTTP boundary against a scoped repository double."""

from typing import Any
from unittest.mock import Mock
from uuid import UUID

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from api.auth import tokens
from api.routes import site_lifecycle_seo as route


SITE = "seo-pilot"
ACTOR = UUID(int=126)
VERSION = UUID(int=42)
NEXT = UUID(int=43)
PATH = f"/owner/v1/sites/{SITE}/seo-draft"
AUTH = {"Authorization": "Bearer fixture", "X-Tenant-Id": SITE}
CHANGE = {"type": "upsertRedirect", "sourcePath": "/previous", "targetPath": "/new", "statusCode": 308}


def result(version: UUID) -> dict[str, Any]:
    return {
        "siteId": SITE, "version": str(version),
        "pages": [{"path": "/", "title": "Home", "public": True, "metadata": {"title": "Home"}}],
        "redirects": [], "approvedShareImagePaths": ["/media/example.png"],
    }


@pytest.fixture
def context(monkeypatch: pytest.MonkeyPatch) -> tuple[TestClient, Mock]:
    monkeypatch.setattr(tokens, "decode_access_token", lambda _: {"sub": str(ACTOR)})
    monkeypatch.setattr(route.settings, "SESSION_COOKIE_NAME", "seo_session")
    monkeypatch.setattr(route.settings, "CSRF_COOKIE_NAME", "seo_csrf")
    repository = Mock(spec=route.SeoDraftRepository)
    repository.read.return_value = result(VERSION)
    repository.edit.return_value = result(NEXT)
    app = FastAPI()
    app.include_router(route.router)
    app.dependency_overrides[route.get_repository] = lambda: repository
    return TestClient(app), repository


def test_read_requires_auth_and_own_site_and_never_caches(context) -> None:
    client, repository = context
    assert client.get(PATH).status_code == 401
    assert client.get(PATH, headers={"Authorization": "Bearer fixture"}).status_code == 400
    assert client.get(PATH, headers={**AUTH, "X-Tenant-Id": "other-site"}).status_code == 404
    repository.read.assert_not_called()

    response = client.get(PATH, headers=AUTH)
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "private, no-store"
    assert response.json() == result(VERSION)
    repository.read.assert_called_once_with(site_id=SITE, user_id=ACTOR)
    assert isinstance(route.get_repository(), route.SeoDraftRepository)


def test_write_requires_cookie_csrf_and_binds_exact_site_and_version(context) -> None:
    client, repository = context
    client.cookies.set("seo_session", "synthetic")
    body = {"siteId": SITE, "expectedVersion": str(VERSION), "change": CHANGE}
    response = client.patch(PATH, json=body, headers=AUTH)
    assert response.status_code == 403 and response.json() == {"detail": "csrf_failed"}
    client.cookies.set("seo_csrf", "csrf-example")
    assert client.patch(PATH, json=body, headers={**AUTH, "X-CSRF-Token": "bad"}).status_code == 403
    headers = {**AUTH, "X-CSRF-Token": "csrf-example"}
    assert client.patch(PATH, json={**body, "siteId": "other-site"}, headers=headers).status_code == 404
    repository.edit.assert_not_called()

    response = client.patch(PATH, json=body, headers=headers)
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "private, no-store"
    assert response.json() == result(NEXT)
    repository.edit.assert_called_once_with(
        site_id=SITE, user_id=ACTOR, expected_version=VERSION, change=CHANGE,
    )


@pytest.mark.parametrize(
    ("kwargs", "status", "detail"),
    [
        ({"content": "payload"}, 415, "seo_draft_json_required"),
        ({"json": {"padding": "a" * 8192}}, 413, "seo_draft_request_too_large"),
        ({"json": {"siteId": SITE, "expectedVersion": str(VERSION), "change": CHANGE,
                   "unknown": "synthetic"}}, 422, "seo_draft_request_invalid"),
        ({"json": {"siteId": SITE, "expectedVersion": str(VERSION),
                   "change": {**CHANGE, "statusCode": 302}}}, 422, "seo_draft_request_invalid"),
    ],
)
def test_write_rejects_invalid_body_before_repository(context, kwargs, status, detail) -> None:
    client, repository = context
    response = client.patch(PATH, headers=AUTH, **kwargs)
    assert response.status_code == status
    assert response.json() == {"detail": detail}
    repository.edit.assert_not_called()


@pytest.mark.parametrize(
    ("verb", "err", "code", "detail"),
    [
        ("GET", route.DraftUnavailable(), 404, "seo_draft_not_found"),
        ("GET", route.DraftInventoryError("private row"), 503, "seo_draft_unavailable"),
        ("PATCH", route.DraftVersionConflict(), 409, "seo_draft_version_conflict"),
        ("PATCH", route.SeoPolicyError("invalid_local_path"), 422, "invalid_local_path"),
        ("PATCH", RuntimeError("private row"), 503, "seo_draft_unavailable"),
    ],
)
def test_storage_errors_preserve_scoped_contract_without_internal_details(
    context, verb, err, code, detail,
) -> None:
    client, repository = context
    if verb == "GET":
        repository.read.side_effect = err
        response = client.get(PATH, headers=AUTH)
    else:
        repository.edit.side_effect = err
        response = client.patch(
            PATH, headers=AUTH,
            json={"siteId": SITE, "expectedVersion": str(VERSION), "change": CHANGE},
        )
    assert response.status_code == code and response.json() == {"detail": detail}
    assert "private row" not in response.text
