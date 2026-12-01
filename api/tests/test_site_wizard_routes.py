from datetime import datetime, timezone
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from api.routes import site_wizard as route
from api.security.request_auth import PublicPrincipal


ACTOR = uuid4()
ATTEMPT = uuid4()
URI = "/site-owner/v1/pilot-site/wizard/attempts"
HEADER = {"X-Tenant-Id": "pilot-site"}
DATA = {"requestId": str(uuid4()), "name": "Atlas Test", "description": "A local site for acceptance.",
        "theme": "obsidian", "modules": ["gallery", "forms"]}


def client(*, peer="127.0.0.1"):
    app = FastAPI()
    app.include_router(route.build_local_router(pilot_site_id="pilot-site", source_commit="a"*40))
    return TestClient(app, client=(peer, 4321))


def auth(monkeypatch, *, recent=True):
    monkeypatch.setattr(
        route, "require_authenticated_principal",
        lambda _req: PublicPrincipal(ACTOR, datetime.now(timezone.utc), recent),
    )
    monkeypatch.setattr(route, "require_permission", lambda **kw: assert_scope(kw))


def assert_scope(kw):
    assert kw == {"user_id": ACTOR, "tenant_id": "pilot-site", "permission": "operations.manage"}


def test_default_router_isnt_in_shared_public_app():
    from pathlib import Path
    assert "build_local_router" not in Path("api/main.py").read_text()


def test_loopback_and_exact_tenant_enforced_before_persistence(monkeypatch):
    def unexpected(*_a, **_kw):
        pytest.fail("No operation expected")
    monkeypatch.setattr(route.site_wizard, "create_attempt", unexpected)
    assert client(peer="192.0.2.10").post(URI, json=DATA, headers=HEADER).status_code == 404
    assert client().post(URI.replace("pilot-site", "other-site"), json=DATA, headers=HEADER).status_code == 404
    assert client().post(URI, json=DATA, headers={"X-Tenant-Id": "other-site"}).status_code == 403
    assert client().post(URI, json=DATA, headers=HEADER).status_code == 401
    auth(monkeypatch, recent=False)
    assert client().post(URI, json=DATA, headers=HEADER).status_code == 404
    auth(monkeypatch)
    monkeypatch.setattr(route, "require_permission", lambda **_kw: deny())
    assert client().post(URI, json=DATA, headers=HEADER).status_code == 404


def deny():
    raise PermissionError("not_found")


@pytest.mark.parametrize("replayed,expected_status", [(False, 201), (True, 200)])
def test_bounded_create_returns_queue_receipt_not_preview_url(monkeypatch, replayed, expected_status):
    auth(monkeypatch)

    def create(intent):
        assert intent.actor == ACTOR and intent.site_id == "pilot-site"
        assert intent.source_commit == "a" * 40
        return {"status": "queued", "previewUrl": None}, replayed

    monkeypatch.setattr(route.site_wizard, "create_attempt", create)
    resp = client().post(URI, json=DATA, headers=HEADER)
    assert resp.status_code == expected_status and resp.headers["Cache-Control"] == "no-store"
    assert resp.json() == {"status": "queued", "previewUrl": None}


def test_get_and_cancel_only_use_caller_scope(monkeypatch):
    auth(monkeypatch)
    receipt = {"attemptId": str(ATTEMPT), "status": "canceled"}

    def lookup(**kw):
        assert kw == {"site_id": "pilot-site", "actor": ACTOR, "attempt_id": ATTEMPT}
        return receipt

    def cancel(**kw):
        assert kw.pop("expected_revision") == 1
        return lookup(**kw)

    monkeypatch.setattr(route.site_wizard, "lookup", lookup)
    monkeypatch.setattr(route.site_wizard, "cancel", cancel)
    assert client().get(f"{URI}/{ATTEMPT}", headers=HEADER).json() == receipt
    assert client().post(f"{URI}/{ATTEMPT}/cancel", json={"expectedRevision": 1}, headers=HEADER).json() == receipt
    assert client().post(f"{URI}/{ATTEMPT}/cancel", json={"expectedRevision": True},
                         headers=HEADER).status_code == 422


def test_conflict_is_explanatory_and_missing_is_not_found(monkeypatch):
    auth(monkeypatch)

    def conflict(_intent):
        raise route.site_wizard.WizardConflict("wizard_replay_conflict")

    monkeypatch.setattr(route.site_wizard, "create_attempt", conflict)
    monkeypatch.setattr(route.site_wizard, "lookup", lambda **_kw: None)
    monkeypatch.setattr(route.site_wizard, "cancel", lambda **_kw: None)
    assert client().post(URI, json=DATA, headers=HEADER).json() == {"detail": "wizard_replay_conflict"}
    assert client().get(f"{URI}/{ATTEMPT}", headers=HEADER).status_code == 404
    assert client().post(f"{URI}/{ATTEMPT}/cancel", json={"expectedRevision": 1},
                         headers=HEADER).status_code == 404


def test_invalid_source_cannot_register():
    with pytest.raises(ValueError, match="wizard_source_unavailable"):
        route.build_local_router(pilot_site_id="pilot-site", source_commit="main")
