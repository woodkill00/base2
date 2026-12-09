from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest
from api.routes import lead_inbox as routes
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient


@pytest.fixture()
def lead_api(monkeypatch):
    actor, submission = uuid4(), uuid4()
    calls = []
    summary = {
        'submissionId': str(submission),
        'formKey': 'contact',
        'receivedAt': datetime.now(UTC),
        'status': 'new',
        'revision': 1,
        'assigneeId': None,
    }

    class Repository:
        def find(self, **kwargs):
            calls.append(kwargs)
            if kwargs.get('submission'):
                return {**summary, 'fields': {'message': 'synthetic contact'}, 'notes': []}
            return [{**summary, 'fields': {'message': 'must not appear in list'}}] * 2

        def assignees(self, **kwargs):
            calls.append(kwargs)
            return [{'id': str(actor), 'displayName': 'Owner', 'email': 'not exposed'}]

        def patch(self, **kwargs):
            calls.append(kwargs)
            return {'revision': 2} if kwargs['revision'] == 1 else {'error': 'revision_conflict'}

    app = FastAPI()
    app.include_router(routes.router, prefix='/api')
    app.dependency_overrides[routes.get_repository] = Repository
    monkeypatch.setattr(routes, 'SITE_MANIFEST', {'siteId': 'test-site', 'modules': [{'id': 'forms', 'enabled': True}]})
    monkeypatch.setenv('BASE2_LEAD_INBOX_SITES', 'test-site')
    monkeypatch.setattr(routes.settings, 'TOKEN_PEPPER', 'synthetic-test-cursor-signing-only')

    def authenticate(request):
        if request.headers.get('Authorization') != 'Bearer synthetic':
            raise HTTPException(401, 'not_authenticated')
        return SimpleNamespace(user_id=actor)

    monkeypatch.setattr(routes, 'require_authenticated_principal', authenticate)
    headers = {'X-Tenant-Id': 'test-site', 'Authorization': 'Bearer synthetic'}
    return TestClient(app), headers, submission, calls


def test_listing_opt_in_auth_selects_tenant_and_omits_payload(lead_api, monkeypatch):
    client, headers, _, calls = lead_api
    response = client.get('/api/leads/v1?limit=1&assignment=unassigned', headers=headers)
    assert response.status_code == 200
    assert response.headers['cache-control'] == 'private, no-store'
    cursor = response.json()['nextCursor']
    assert cursor
    assert (
        client.get('/api/leads/v1', params={'cursor': cursor}, headers=headers).status_code == 400
    )
    assert (
        client.get(
            '/api/leads/v1', params={'cursor': cursor, 'assignment': 'unassigned'}, headers=headers
        ).status_code
        == 200
    )
    assert calls[-1]['before_at'] is not None
    assert 'fields' not in response.json()['items'][0]
    assert calls[-1]['site'] == 'test-site' and calls[-1]['assignment'] == 'unassigned'
    assert client.get('/api/leads/v1', headers={'X-Tenant-Id': 'test-site'}).status_code == 401
    monkeypatch.setenv('BASE2_LEAD_INBOX_SITES', 'test-site,other-site')
    denied = {**headers, 'X-Tenant-Id': 'other-site'}
    assert client.get('/api/leads/v1', headers=denied).status_code == 404
    monkeypatch.delenv('BASE2_LEAD_INBOX_SITES')
    assert client.get('/api/leads/v1', headers=headers).status_code == 404
    assert len(calls) == 2


def test_patch_is_revision_bound_and_validation_never_echoes_private_body(lead_api):
    client, headers, submission, calls = lead_api
    path = f'/api/leads/v1/{submission}'
    assert client.get(path, headers=headers).json()['fields']['message'] == 'synthetic contact'
    out = client.patch(path, json={'expectedRevision': 1, 'note': '  note  '}, headers=headers)
    assert out.status_code == 200 and out.json() == {'revision': 2}
    assert calls[-1]['note'] == 'note'
    assert (
        client.patch(
            path,
            json={'expectedRevision': 2, 'status': 'in_progress'},
            headers=headers,
        ).status_code
        == 409
    )
    bad = client.patch(
        path,
        json={'expectedRevision': 1, 'note': 'PRIVATE\x00'},
        headers=headers,
    )
    assert bad.status_code == 422 and 'PRIVATE' not in bad.text
    assert (
        client.patch(
            path,
            content='x' * (routes.PATCH_LIMIT + 1),
            headers={**headers, 'Content-Type': 'application/json'},
        ).status_code
        == 413
    )


def test_cookie_bearing_mutation_needs_csrf(lead_api, monkeypatch):
    client, headers, submission, calls = lead_api
    monkeypatch.setattr(routes.settings, 'SESSION_COOKIE_NAME', 'site_session')
    monkeypatch.setattr(routes.settings, 'CSRF_COOKIE_NAME', 'site_csrf')
    client.cookies.set('site_session', 'test-session')
    client.cookies.set('site_csrf', 'test-token')
    path = f'/api/leads/v1/{submission}'
    body = {'expectedRevision': 1, 'status': 'in_progress'}
    assert client.patch(path, json=body, headers=headers).status_code == 403
    assert not calls
    assert (
        client.patch(
            path,
            json=body,
            headers={**headers, 'X-CSRF-Token': 'test-token'},
        ).status_code
        == 200
    )


def test_assignee_choices_are_bounded_and_have_no_email(lead_api):
    client, headers, _, calls = lead_api
    out = client.get('/api/leads/v1/assignees?prefix=Ow', headers=headers)
    assert out.status_code == 200 and calls[-1]['prefix'] == 'Ow'
    assert set(out.json()['items'][0]) == {'id', 'displayName'}


def test_compose_wires_inbox_opt_out_by_default_and_backend_denies_every_private_route(lead_api, monkeypatch):
    from pathlib import Path

    import yaml

    root = Path(__file__).resolve().parents[3]
    compose = yaml.safe_load((root / 'local.docker.yml').read_text())
    assert 'BASE2_LEAD_INBOX_UI=${BASE2_LEAD_INBOX_UI:-false}' in compose['services']['react-app']['build']['args']
    assert 'BASE2_LEAD_INBOX_SITES=${BASE2_LEAD_INBOX_SITES:-}' in compose['services']['api']['environment']

    client, headers, submission, calls = lead_api
    monkeypatch.delenv('BASE2_LEAD_INBOX_SITES')
    for method, path, params in (
        ('GET', '/api/leads/v1', {}),
        ('GET', '/api/leads/v1/assignees', {}),
        ('GET', f'/api/leads/v1/{submission}', {}),
        ('PATCH', f'/api/leads/v1/{submission}', {'json': {'expectedRevision': 1, 'note': 'synthetic'}}),
    ):
        denied = client.request(method, path, headers=headers, **params)
        assert denied.status_code == 404 and denied.json() == {'detail': 'lead_not_found'}
        assert denied.headers['cache-control'] == 'no-store'
    assert not calls

    monkeypatch.setenv('BASE2_LEAD_INBOX_SITES', 'test-site')
    assert client.get('/api/leads/v1', headers=headers).status_code == 200
    assert len(calls) == 1
