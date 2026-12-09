"""Local release-bound operator contract, fixtures contain no real site data."""

from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import UUID

import pytest

from api.services.owner_site_health import scan_catalog
from api.services.owner_site_health_operator import (
    ExpectedHealthRelease,
    LocalDatabaseRole,
    LocalHealthOperator,
    OperatorHealthError,
    active_catalog,
)

SITE = 'fixture-alpha'
PROFILE = 'a' * 64
DIGEST = 'b' * 64
RELEASE = UUID(int=123)
NOW = datetime(2026, 12, 1, 12, tzinfo=UTC)


def serving(
    *, site=SITE, mode='active', generation=1, release=RELEASE, digest=DIGEST, profile=PROFILE
):
    payload = {
        'pages': {'/': {'bodyText': 'Not link input: https://example.com'}, '/about': {}},
        'redirects': {'/old': {'targetPath': '/about', 'statusCode': 301}},
        'navigation': [{'path': '/about', 'label': 'About'}],
        'metadata': {'/about': {'canonicalPath': '/'}},
        'sourceRevisions': {'site': profile},
    }
    return SimpleNamespace(
        site_id=site,
        mode=mode,
        snapshot=SimpleNamespace(
            site_id=site,
            generation=generation,
            release_id=release,
            digest=digest,
            manifest=SimpleNamespace(payload=lambda: payload),
        ),
    )


EXPECTED = ExpectedHealthRelease(SITE, 1, RELEASE, DIGEST, PROFILE)


def test_derive_closed_links_from_active_release_body_is_never_read():
    catalog = active_catalog(serving(), EXPECTED)
    assert {route.path: route.targets for route in catalog.routes} == {
        '/': ('/about',),
        '/about': ('/',),
        '/old': ('/about',),
    }
    assert scan_catalog(SITE, catalog, NOW).result == 'healthy'
    oversized = serving()
    oversized.snapshot.manifest.payload = lambda: {
        'sourceRevisions': {'site': PROFILE},
        'pages': {f'/route-{index}': {} for index in range(201)},
        'redirects': {},
    }
    assert scan_catalog(SITE, active_catalog(oversized, EXPECTED), NOW).result == 'partial'


@pytest.mark.parametrize(
    'changes',
    [
        {'site': 'different'},
        {'mode': 'legacy'},
        {'generation': 2},
        {'release': UUID(int=999)},
        {'digest': 'c' * 64},
        {'profile': 'd' * 64},
    ],
)
def test_fail_closed_when_provenance_or_release_state_changes(changes):
    with pytest.raises(OperatorHealthError):
        active_catalog(serving(**changes), EXPECTED)


def test_operator_disabled_and_requires_distinct_roles_same_db(monkeypatch):
    reader = LocalDatabaseRole(5432, 'fixture', 'reader', 'do-not-log')
    writer = LocalDatabaseRole(5432, 'fixture', 'writer', 'do-not-log')
    assert 'do-not-log' not in repr(reader)
    with pytest.raises(OperatorHealthError):
        LocalHealthOperator(reader, reader, lambda _site: True)
    with pytest.raises(OperatorHealthError):
        LocalHealthOperator(
            reader, LocalDatabaseRole(1234, 'fixture', 'writer', ''), lambda _site: True
        )
    first = LocalHealthOperator(reader, writer, lambda _site: False)
    with pytest.raises(OperatorHealthError, match='site_health_operator_not_admitted'):
        first.observe(EXPECTED)
    monkeypatch.setenv('ENV', 'production')
    second = LocalHealthOperator(reader, writer, lambda _site: True)
    with pytest.raises(OperatorHealthError, match='site_health_operator_not_admitted'):
        second.prune(SITE)
