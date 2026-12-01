from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from api.repositories.lifecycle_release import PUBLISH, READ, ROLLBACK
from api.routes.lifecycle_release import ReleaseScope, build_lifecycle_release_router
from api.services.lifecycle_release import ReleaseError


@pytest.fixture
def contract():
    actor, release_id, approval_id = uuid4(), uuid4(), uuid4()
    repo = Mock()
    repo.review.return_value = {
        'releaseId': str(release_id),
        'digest': 'a' * 64,
        'baseGeneration': 3,
        'currentGeneration': 3,
        'changes': {
            surface: [] for surface in ('pages', 'metadata', 'navigation', 'redirects', 'media')
        },
        'evidence': {'status': 'pending', 'checkedAt': None, 'action': 'run_checks'},
        'internalNotes': 'server-only',
    }
    repo.history.return_value = [
        {
            'generation': 3,
            'releaseId': str(release_id),
            'previousReleaseId': None,
            'mode': 'publish',
            'activatedAt': '2026-12-01T13:00:00Z',
            'internalNotes': 'server-only',
        }
    ]
    repo.approve.return_value = approval_id
    repo.activate.return_value = SimpleNamespace(
        release_id=release_id, generation=4, digest='a' * 64
    )
    calls = []

    def admit(request, *, permission, mutation):
        calls.append((permission, mutation))
        if request.headers.get('x-test-opt-in') != 'yes':
            raise PermissionError('private internal site')
        if mutation and request.headers.get('x-test-fresh-csrf') != 'yes':
            raise HTTPException(403, 'recent_reauthentication_required')
        if request.headers.get('x-test-scope') == 'untrusted':
            return ReleaseScope('bad/site', actor)
        return ReleaseScope('pilot-a', actor)

    app = FastAPI()
    app.include_router(build_lifecycle_release_router(repository=repo, admit=admit))
    return (
        TestClient(app),
        repo,
        calls,
        actor,
        release_id,
        approval_id,
        '/site-lifecycle/v1/releases',
        {'x-test-opt-in': 'yes', 'x-test-fresh-csrf': 'yes', 'x-tenant-id': 'pilot-b'},
    )


def test_private_reads_and_server_scope(contract):
    client, repo, calls, actor, release, _, root, headers = contract
    assert client.get(f'{root}/{release}').status_code == 404
    repo.review.assert_not_called()
    denied = client.get(f'{root}/{release}', headers={**headers, 'x-test-scope': 'untrusted'})
    assert denied.status_code == 404
    assert 'bad/site' not in denied.text
    allowed = client.get(f'{root}/{release}', headers=headers)
    assert allowed.status_code == 200
    assert allowed.headers['cache-control'] == 'no-store'
    assert calls[-1] == (READ, False)
    repo.review.assert_called_once_with(site_id='pilot-a', actor=actor, release_id=release)
    allowed_history = client.get(f'{root}/history', headers=headers)
    assert allowed_history.json()['items'][0]['generation'] == 3
    assert 'server-only' not in allowed_history.text
    assert 'server-only' not in allowed.text
    assert allowed_history.headers['cache-control'] == 'no-store'
    assert client.get(f'{root}/history?limit=101', headers=headers).status_code == 422


@pytest.mark.parametrize('mode,permission', [('publish', PUBLISH), ('rollback', ROLLBACK)])
def test_mutations_require_admission_and_exact_arguments(contract, mode, permission):
    client, repo, calls, actor, release, approval, root, headers = contract
    body = {'digest': 'a' * 64, 'expectedGeneration': 3, 'mode': mode}
    no_csrf = {**headers, 'x-test-fresh-csrf': 'no'}
    denied = client.post(f'{root}/{release}/approve', json=body, headers=no_csrf)
    assert denied.status_code == 403
    assert denied.json()['detail'] == 'recent_reauthentication_required'
    repo.approve.assert_not_called()
    approved = client.post(f'{root}/{release}/approve', json=body, headers=headers)
    assert approved.status_code == 200
    assert approved.json() == {**body, 'approvalId': str(approval), 'releaseId': str(release)}
    assert approved.headers['cache-control'] == 'no-store'
    assert calls[-1] == (permission, True)
    repo.approve.assert_called_once_with(
        site_id='pilot-a',
        actor=actor,
        release_id=release,
        manifest_digest=body['digest'],
        expected_generation=3,
        mode=mode,
    )
    repo.activate.assert_not_called()
    activated = client.post(
        f'{root}/{release}/activate', json={**body, 'approvalId': str(approval)}, headers=headers
    )
    assert activated.json() == {
        'releaseId': str(release),
        'generation': 4,
        'digest': body['digest'],
    }
    assert calls[-1] == (permission, True)
    repo.activate.assert_called_once_with(
        site_id='pilot-a',
        actor=actor,
        release_id=release,
        approval_id=approval,
        manifest_digest=body['digest'],
        expected_generation=3,
        mode=mode,
    )
    revoked = client.post(
        f'{root}/approvals/{approval}/revoke', json={'mode': mode}, headers=headers
    )
    assert revoked.json() == {'status': 'revoked', 'approvalId': str(approval)}
    repo.revoke.assert_called_once_with(
        site_id='pilot-a', actor=actor, approval_id=approval, mode=mode
    )


@pytest.mark.parametrize(
    'extra',
    [
        {'siteId': 'pilot-b'},
        {'actor': str(uuid4())},
        {'healthy': True},
        {'manifest': {}},
        {'expectedGeneration': '3'},
        {'expectedGeneration': True},
        {'mode': 'force'},
        {'digest': 'x'},
    ],
)
def test_client_cannot_supply_authority_or_integrity_fields(contract, extra):
    client, repo, _, _, release, _, root, headers = contract
    body = {'digest': 'a' * 64, 'expectedGeneration': 3, 'mode': 'publish', **extra}
    assert client.post(f'{root}/{release}/approve', json=body, headers=headers).status_code == 422
    repo.approve.assert_not_called()
    for suffix in ('/attest', '/prepare'):
        assert client.post(root + suffix, json={}, headers=headers).status_code in {404, 405}
    repo.attest.assert_not_called()
    repo.prepare.assert_not_called()


def test_errors_are_stable_and_implementation_details_not_echoed(contract):
    client, repo, _, _, release, _, root, headers = contract
    for error, code, detail in (
        ('site_release_stale', 409, 'site_release_stale'),
        ('site_release_approval_required', 409, 'site_release_approval_required'),
        ('private credential path', 503, 'site_release_unavailable'),
    ):
        repo.review.side_effect = ReleaseError(error)
        result = client.get(f'{root}/{release}', headers=headers)
        assert result.status_code == code
        assert result.json()['detail'] == detail
        assert result.headers['cache-control'] == 'no-store'
