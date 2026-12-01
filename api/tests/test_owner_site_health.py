"""Synthetic contracts for separate owner health signals."""

from datetime import UTC, datetime, timedelta
from time import monotonic
from uuid import UUID

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from api.routes.owner_site_health import build_owner_site_health_router
from api.services.owner_site_health import (
    Catalog,
    Evidence,
    Observation,
    Route,
    due,
    project,
    scan_catalog,
)

NOW = datetime(2026, 12, 1, 12, tzinfo=UTC)
ACTOR = UUID(int=1)


def obs(result, age=0, count=0):
    return Observation(NOW - timedelta(minutes=age), result, count)


def test_no_attempt_is_not_healthy_and_exact_expiry():
    view = project(
        Evidence(
            'alpha',
            True,
            releases=obs('healthy'),
            deliveries_enabled=True,
            links=obs('healthy', 45),
        ),
        NOW,
    )
    assert [x.state for x in view.checks] == ['healthy', 'unknown', 'healthy']
    stale = project(Evidence('alpha', True, links=obs('failed', 46, 1)), NOW)
    assert [x.state for x in stale.checks] == ['unknown', 'disabled', 'stale']
    assert stale.checks[2].observed_at == NOW - timedelta(minutes=46)
    assert stale.checks[2].failure_count == 1


def test_fail_closed_and_controlled_actions():
    disabled = project(Evidence('alpha', False, links=obs('healthy')), NOW)
    assert all(x.state == 'disabled' and x.observed_at is None for x in disabled.checks)
    view = project(
        Evidence(
            'alpha',
            True,
            releases=obs('PRIVATE ERROR user@example.com'),
            deliveries_enabled=True,
            deliveries=obs('failed', count=2),
            links=obs('partial', count=1),
        ),
        NOW,
    )
    assert [x.state for x in view.checks] == ['unknown', 'failed', 'partial']
    assert view.checks[1].failure_count == 2
    assert 'example.com' not in str(view) and 'PRIVATE' not in str(view)
    assert all(x.action.startswith(('review_', 'wait_', 'check_', 'none')) for x in view.checks)

    masked = Observation(
        NOW, 'failed', 3, ('/approved', 'https://example.com/a', '/people/foo@example.com')
    )
    view = project(Evidence('alpha', True, masked, True, masked, masked), NOW)
    assert [x.affected_routes for x in view.checks] == [(), (), ('/approved',)]
    old = project(Evidence('alpha', True, links=obs('healthy', age=45_000)), NOW)
    assert old.checks[2].state == 'unknown' and old.checks[2].observed_at is None


def test_scan_approved_catalog_only_and_explicit_bounds():
    catalog = Catalog(
        'alpha',
        True,
        (
            Route('/', ('/about', 'https://example.com/a', '/missing')),
            Route('/about', ()),
        ),
        complete=True,
    )
    result = scan_catalog('alpha', catalog, NOW)
    assert result.result == 'failed' and result.count == 1
    assert result.paths == ('/',)
    assert not due(NOW - timedelta(minutes=14), NOW)
    assert due(NOW - timedelta(minutes=15), NOW)
    check = project(Evidence('alpha', True, links=result), NOW).checks[2]
    assert check.affected_routes == ('/',)
    assert scan_catalog('beta', catalog, NOW).result == 'unknown'
    assert scan_catalog('alpha', Catalog('alpha', False, (), True), NOW).result == 'disabled'
    assert scan_catalog('alpha', Catalog('alpha', True, (), True), NOW).result == 'unknown'
    oversized = Catalog('alpha', True, tuple(Route(f'/p{i}', ()) for i in range(201)), True)
    assert scan_catalog('alpha', oversized, NOW).result == 'partial'
    flood = Catalog('alpha', True, (Route('/', ('/local',) * 51),), True)
    assert scan_catalog('alpha', flood, NOW).result == 'partial'
    elapsed = iter([0.0, 61.0])
    assert scan_catalog('alpha', catalog, NOW, clock=lambda: next(elapsed)).result == 'partial'
    partial = Catalog('alpha', True, (Route('/', ('/omitted',)),), False)
    assert scan_catalog('alpha', partial, NOW, clock=monotonic).count == 0


def test_fastapi_entrypoint_denies_nonowners_wrong_site_and_redacts_errors():
    read = []

    def actor(request):
        if request.headers.get('authorization') != 'Bearer fixture':
            raise HTTPException(401, 'not_authenticated')
        return ACTOR

    def owner(user, tenant):
        return user == ACTOR and tenant in {'alpha', 'mismatch', 'offline'}

    def source(tenant):
        read.append(tenant)
        if tenant == 'offline':
            raise RuntimeError('secret foo@example.com')
        return Evidence(
            'beta' if tenant == 'mismatch' else tenant, True, links=obs('partial', count=1)
        )

    app = FastAPI()
    app.include_router(
        build_owner_site_health_router(actor=actor, is_owner=owner, read=source, clock=lambda: NOW),
        prefix='/api',
    )
    client = TestClient(app)
    url = '/api/site-health/v1/summary'
    assert client.get(url).status_code == 401

    def get(tenant):
        return client.get(url, headers={'Authorization': 'Bearer fixture', 'X-Tenant-Id': tenant})

    assert get('beta').status_code == 404 and read == []
    assert get('mismatch').status_code == 404
    offline = get('offline')
    assert offline.status_code == 503 and offline.json() == {'detail': 'site_health_unavailable'}
    response = get('alpha')
    assert response.status_code == 200
    assert response.headers['cache-control'] == 'no-store'
    assert response.json()['checks'][2]['state'] == 'partial'
    assert 'tenant' not in response.text and 'actor' not in response.text
