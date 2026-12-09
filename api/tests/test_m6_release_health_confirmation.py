"""Feature 126 dashboard snapshots must agree at the last release read."""
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.repositories.owner_site_health import (
    DeliverySignal,
    LinkSignal,
    ReleaseIdentity,
    ReleaseSignal,
    build_read_adapter,
)
from api.routes.owner_site_health import build_owner_site_health_router
from api.services.owner_site_health import Observation, project

TENANT = 'site-a'
ACTOR = UUID(int=1)
NOW = datetime(2026, 12, 1, tzinfo=UTC)
FIRST = ReleaseIdentity(1, 'a' * 64)
ROLLBACK = ReleaseIdentity(3, 'a' * 64)
LINK = Observation(NOW - timedelta(minutes=1), 'failed', 1, ('/approved',))
DELIVERY = Observation(NOW - timedelta(minutes=2), 'failed', 2,
                       ('https://redacted.example.invalid/path',))


@pytest.mark.parametrize('second', [
    ReleaseSignal(TENANT, Observation(NOW, 'healthy'), ReleaseIdentity(2, 'b' * 64)),
    ReleaseSignal(TENANT, Observation(NOW, 'healthy'), ROLLBACK),
    ReleaseSignal(TENANT, Observation(NOW, 'healthy'), ReleaseIdentity(1, 'b' * 64)),
    ReleaseSignal('other-site', Observation(NOW, 'healthy'), FIRST),
    ReleaseSignal(TENANT, Observation(NOW, 'disabled')),
    None,
    RuntimeError('internal-secret redacted.example.invalid'),
])
def test_final_confirmation_discards_old_release_and_catalog_not_delivery(second):
    ordered = []

    def released(site):
        assert site == TENANT
        ordered.append('release')
        if len(ordered) == 1:
            return ReleaseSignal(site, Observation(NOW - timedelta(minutes=3), 'healthy'), FIRST)
        if isinstance(second, Exception):
            raise second
        return second

    def delivery(site):
        ordered.append('delivery')
        return DeliverySignal(site, True, DELIVERY)

    def links(site, *, expected_release):
        ordered.append('bound-catalog')
        assert site == TENANT and expected_release == FIRST
        return LINK

    route = build_owner_site_health_router(
        read=build_read_adapter(
            opted_in=lambda site: site == TENANT,
            release_source=released,
            delivery_source=delivery,
            bound_links=links,
        ),
        clock=lambda: NOW,
        actor=lambda request: ACTOR,
        is_owner=lambda actor, site: actor == ACTOR and site == TENANT,
    )
    app = FastAPI()
    app.include_router(route, prefix='/api')
    with TestClient(app) as client:
        response = client.get('/api/site-health/v1/summary', headers={'X-Tenant-Id': TENANT})
    assert ordered == ['release', 'delivery', 'bound-catalog', 'release']
    assert response.status_code == 200
    assert response.headers['cache-control'] == 'no-store'
    release, delivery_check, link = response.json()['checks']
    assert release['state'] == link['state'] == 'unknown'
    assert release['observed_at'] is link['observed_at'] is None
    assert release['failure_count'] is link['failure_count'] is None
    assert link['affected_routes'] == []
    assert delivery_check['state'] == 'failed' and delivery_check['failure_count'] == 2
    serialized = response.text
    for private in ('/approved', 'redacted.example.invalid', 'internal-secret', 'generation', 'digest'):
        assert private not in serialized


def test_matching_confirmation_uses_latest_release_evidence_and_keeps_stamp():
    releases = iter([
        ReleaseSignal(TENANT, Observation(NOW - timedelta(minutes=2), 'healthy'), ROLLBACK),
        ReleaseSignal(TENANT, Observation(NOW, 'failed', 1), ROLLBACK),
    ])

    def links(site, *, expected_release):
        assert site == TENANT and expected_release == ROLLBACK
        return LINK

    adapter = build_read_adapter(
        opted_in=lambda site: True,
        release_source=lambda site: next(releases),
        delivery_source=lambda site: DeliverySignal(site, False, None),
        bound_links=links,
    )
    current = project(adapter(TENANT), NOW).checks
    assert [check.state for check in current] == ['failed', 'disabled', 'failed']
    assert current[0].observed_at == NOW
    assert current[2].observed_at == LINK.observed_at
    assert current[2].affected_routes == ('/approved',)


@pytest.mark.parametrize('stamp', [None, FIRST, ROLLBACK])
def test_custom_catalog_cannot_bypass_exact_release_stamp(stamp):
    adapter = build_read_adapter(
        opted_in=lambda site: True,
        release_source=lambda site: ReleaseSignal(site, Observation(NOW, 'healthy'), ROLLBACK),
        delivery_source=lambda site: None,
        link_source=lambda site: LinkSignal(site, Observation(NOW, 'healthy'), stamp),
    )
    rel, _, links = project(adapter(TENANT), NOW).checks
    assert rel.state == 'healthy'
    assert links.state == ('healthy' if stamp == ROLLBACK else 'unknown')


def test_unbound_positive_release_never_reads_catalog_or_shows_healthy():
    adapter = build_read_adapter(
        opted_in=lambda site: True,
        release_source=lambda site: ReleaseSignal(site, Observation(NOW, 'healthy')),
        delivery_source=lambda site: None,
        bound_links=lambda *_args, **_kwargs: pytest.fail('unbound catalog was read'),
    )
    assert [check.state for check in project(adapter(TENANT), NOW).checks] == ['unknown'] * 3
