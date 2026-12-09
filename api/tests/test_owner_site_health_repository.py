"""Synthetic adapter contracts and opt-in native PostgreSQL evidence for M6."""

from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
import os

import pytest

from api.repositories.owner_site_health import (
    DeliverySignal,
    LinkSignal,
    ReleaseIdentity,
    ReleaseSignal,
    build_read_adapter,
    prune_local_expired,
    read_latest,
    record_local_catalog,
)
from api.services.owner_site_health import Catalog, Observation, Route, project

IDENTITY = ReleaseIdentity(1, 'a' * 64)


def test_disabled_adapter_never_reads_any_sources():
    def prohibited(site):
        pytest.fail(f'disabled adapter called source for {site}')

    adapter = build_read_adapter(
        opted_in=lambda site: False,
        release_source=prohibited,
        delivery_source=prohibited,
        link_source=prohibited,
    )
    assert not adapter('alpha').enabled


def test_adapter_enforces_tenant_and_does_not_invent_delivery_outcome():
    clock = datetime.now(UTC)
    adapter = build_read_adapter(
        opted_in=lambda site: True,
        release_source=lambda site: ReleaseSignal(site, Observation(clock, 'healthy'), IDENTITY),
        delivery_source=lambda site: DeliverySignal(site, True, None),
        link_source=lambda site: None,
    )
    assert [x.state for x in project(adapter('alpha'), clock).checks] == [
        'healthy',
        'unknown',
        'unknown',
    ]
    adapter = build_read_adapter(
        opted_in=lambda site: True,
        release_source=lambda site: ReleaseSignal('other', None),
        delivery_source=lambda site: None,
        link_source=lambda site: pytest.fail('cross-site source reached catalog'),
    )
    with pytest.raises(ValueError, match='site_health_source_mismatch'):
        adapter('alpha')

    adapter = build_read_adapter(
        opted_in=lambda site: True,
        release_source=lambda site: None,
        delivery_source=lambda site: None,
        link_source=lambda site: LinkSignal(site, None),
    )
    assert [x.state for x in project(adapter('alpha'), clock).checks] == ['unknown'] * 3
    conflicting = build_read_adapter(
        opted_in=lambda site: True,
        release_source=lambda site: None,
        delivery_source=lambda site: None,
        link_source=lambda site: LinkSignal('other', None),
    )
    with pytest.raises(ValueError, match='site_health_source_mismatch'):
        conflicting('alpha')


def test_no_local_writer_for_disabled_wrong_site_or_revoked():
    catalog = Catalog('alpha', True, (Route('/', ()),), True)

    def forbidden(**kwargs):
        pytest.fail('a disabled operation obtained a writer')

    assert not record_local_catalog(
        'alpha', catalog, opted_in=lambda site: False, writer_connection=forbidden, release=IDENTITY
    )
    assert not record_local_catalog(
        'other', catalog, opted_in=lambda site: True, writer_connection=forbidden, release=IDENTITY
    )
    seen = iter([True, False])
    assert not record_local_catalog(
        'alpha',
        catalog,
        opted_in=lambda site: next(seen),
        writer_connection=forbidden,
        release=IDENTITY,
    )


@pytest.mark.integration
def test_native_write_cadence_retention_and_rls():
    if not (dsn := os.environ.get('BASE2_HEALTH_TEST_DSN')):
        pytest.skip('requires the isolated Feature 126 local PostgreSQL migration fixture')
    import psycopg2

    @contextmanager
    def bound(role, tenant_id=None):
        conn = psycopg2.connect(dsn)
        try:
            with conn.cursor() as cur:
                # Fixed roles in the native local fixture only.
                if role == 'health_writer':
                    cur.execute('SET LOCAL ROLE health_writer')
                elif role == 'health_api':
                    cur.execute('SET LOCAL ROLE health_api')
                if tenant_id:
                    cur.execute("SELECT set_config('app.tenant_id', %s, true)", (tenant_id,))
            yield conn
        finally:
            conn.close()

    def writer(*, tenant_id):
        return bound('health_writer', tenant_id)

    def reader(*, tenant_id):
        return bound('health_api', tenant_id)

    now = datetime.now(UTC)
    old = Catalog('alpha', True, (Route('/', ('/missing',)),), True)
    fixed = Catalog('alpha', True, (Route('/', ()),), True)
    beta = Catalog('second', True, (Route('/beta', ()),), True)

    def write(site, catalog, when):
        return record_local_catalog(
            site,
            catalog,
            opted_in=lambda site: True,
            writer_connection=writer,
            release=IDENTITY,
            clock=lambda: when,
        )

    # Independent new sites in a fresh database, no data shared with other agents.
    assert write('alpha', old, now - timedelta(minutes=20))
    assert not write('alpha', fixed, now - timedelta(minutes=6))
    assert read_latest('alpha', expected_release=IDENTITY, connect=reader).paths == ('/',)
    assert write('alpha', fixed, now - timedelta(minutes=5))
    assert read_latest('alpha', expected_release=IDENTITY, connect=reader).result == 'healthy'
    assert read_latest('alpha', connect=reader) is None
    assert (
        read_latest(
            'alpha', expected_release=ReleaseIdentity(2, IDENTITY.manifest_digest), connect=reader
        )
        is None
    )
    assert (
        read_latest('alpha', expected_release=ReleaseIdentity(1, 'b' * 64), connect=reader) is None
    )
    assert write('second', beta, now - timedelta(minutes=10))
    assert prune_local_expired('alpha', writer_connection=writer) == 0

    table = 'sitecontent_ownersitehealthobservation'
    with bound('health_api', 'alpha') as conn, conn.cursor() as cur:
        cur.execute(f'SELECT site_id FROM {table}')
        assert cur.fetchall() == [('alpha',)]
        with pytest.raises(psycopg2.errors.InsufficientPrivilege):
            cur.execute(f'UPDATE {table} SET status=%s', ('partial',))

    with bound('health_api') as conn, conn.cursor() as cur:
        cur.execute(f'SELECT site_id FROM {table}')
        assert cur.fetchall() == []

    with (
        writer(tenant_id='alpha') as conn,
        conn.cursor() as cur,
        pytest.raises(psycopg2.errors.CheckViolation),
    ):
        cur.execute(
            f'UPDATE {table} SET status=%s,failure_count=1,affected_routes=%s',
            ('failed', '["https://example.com"]'),
        )
    with (
        writer(tenant_id='alpha') as conn,
        conn.cursor() as cur,
        pytest.raises(psycopg2.errors.InsufficientPrivilege),
    ):
        cur.execute(
            f'INSERT INTO {table} (site_id,observed_at,status,failure_count,affected_routes) VALUES (%s,%s,%s,0,%s)',
            ('third', now, 'unknown', '[]'),
        )

    with bound('fixture_admin') as conn, conn, conn.cursor() as cur:
        cur.execute(
            f'INSERT INTO {table} (site_id,observed_at,status,failure_count,affected_routes) '
            'VALUES (%s,%s,%s,0,%s)',
            ('unstamped', now, 'healthy', '[]'),
        )
    assert read_latest('unstamped', expected_release=IDENTITY, connect=reader) is None

    # Fixture owner may create an expired historical receipt to exercise RLS/retention.
    with bound('fixture_admin') as conn, conn, conn.cursor() as cur:
        cur.execute(
            f'INSERT INTO {table} (site_id,observed_at,status,failure_count,affected_routes) VALUES (%s,%s,%s,0,%s)',
            ('expired', now - timedelta(days=31), 'unknown', '[]'),
        )
    with bound('health_api', 'expired') as conn, conn.cursor() as cur:
        cur.execute(f'SELECT site_id FROM {table}')
        assert cur.fetchall() == []
    assert prune_local_expired('expired', writer_connection=writer) == 1
