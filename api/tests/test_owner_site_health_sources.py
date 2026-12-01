"""Project only verified redacted M2/M3 evidence; never imply delivery happened."""

from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import pytest

from api.repositories.owner_site_health_sources import (
    DELIVERY_SAMPLE_LIMIT,
    DeliverySnapshot,
    RecordedDelivery,
    build_lifecycle_health_source,
    read_delivery_signal,
    read_release_signal,
)
from api.services.owner_site_health import project

NOW = datetime(2026, 12, 1, 12, tzinfo=UTC)


def clock():
    return NOW


def release(row):
    class Cursor:
        def execute(self, sql, ids):
            assert ids == ('alpha',)
            assert 'LIMIT 1' in sql and 'manifest' not in sql and 'activated_by' not in sql

        def fetchone(self):
            return row

    class Conn:
        @contextmanager
        def cursor(self):
            yield Cursor()

    @contextmanager
    def connect(*, tenant_id):
        assert tenant_id == 'alpha'
        yield Conn()

    return read_release_signal('alpha', connect=connect, clock=clock)


@pytest.mark.parametrize(
    ('row', 'state'),
    [
        (None, None),
        (('alpha', False, True, 1, True, True, NOW), 'disabled'),
        (('alpha', True, False, 1, True, True, NOW), 'disabled'),
        (('alpha', True, True, 0, None, None, None), None),
        (('alpha', True, True, 3, False, True, NOW), 'failed'),
        (('alpha', True, True, 3, True, False, NOW), 'failed'),
        (('alpha', True, True, 3, True, True, NOW - timedelta(hours=25)), 'stale'),
        (('alpha', True, True, 3, True, True, NOW - timedelta(hours=24)), 'healthy'),
        (('alpha', True, True, 3, True, None, None), None),
        (('alpha', True, True, 3, True, True, NOW + timedelta(seconds=1)), None),
    ],
)
def test_m2_scoped_release_truth_table(row, state):
    value = release(row)
    assert value.site == 'alpha'
    assert (value.value.result if value.value else None) == state


def delivery(snapshot):
    def read(site, limit):
        assert site == 'alpha'
        assert limit == DELIVERY_SAMPLE_LIMIT
        return snapshot

    return read_delivery_signal('alpha', read_snapshot=read, clock=clock)


def test_unknown_disabled_and_never_attempted_delivery_are_distinct():
    assert delivery(None) is None
    assert delivery(DeliverySnapshot('alpha', False, False)).enabled is False
    assert delivery(DeliverySnapshot('alpha', True, True)).value is None
    fixture = (
        RecordedDelivery('queued', 0, NOW),
        RecordedDelivery('dead_letter', 0, NOW),
        RecordedDelivery('delivered', 1, NOW - timedelta(days=31), NOW - timedelta(days=32)),
    )
    assert delivery(DeliverySnapshot('alpha', True, True, fixture)).value is None
    invented = RecordedDelivery('delivered', 0, NOW, NOW)
    result = delivery(DeliverySnapshot('alpha', True, True, (invented,)))
    assert result.value.result == 'partial' and result.value.count == 0


def test_requires_explicit_positive_or_failed_delivery_receipts():
    passed = RecordedDelivery('delivered', 1, NOW, NOW)
    failed = RecordedDelivery('dead_letter', 1, NOW)
    result = delivery(DeliverySnapshot('alpha', True, True, (passed,)))
    assert result.value.result == 'healthy'
    result = delivery(DeliverySnapshot('alpha', True, True, (passed, failed)))
    assert result.value.result == 'failed' and result.value.count == 1
    queued = RecordedDelivery('queued', 1, NOW)
    result = delivery(DeliverySnapshot('alpha', True, True, (failed, queued)))
    assert result.value.result == 'partial' and result.value.count == 1
    result = delivery(
        DeliverySnapshot('alpha', True, True, (passed,) * (DELIVERY_SAMPLE_LIMIT + 1))
    )
    assert result.value.result == 'partial'


def test_no_cross_site_blends_and_disabled_source_never_opens():
    with pytest.raises(ValueError, match='site_health_source_mismatch'):
        release(('other', True, True, 3, True, True, NOW))
    with pytest.raises(ValueError, match='site_health_source_mismatch'):
        delivery(DeliverySnapshot('other', True, True))
    adapter = build_lifecycle_health_source(
        opted_in=lambda site: False,
        delivery_snapshot=lambda site, limit: pytest.fail('unexpected read for disabled site'),
    )
    assert all(check.state == 'disabled' for check in project(adapter('alpha'), NOW).checks)


@pytest.mark.integration
def test_native_m2_schema_returns_redacted_current_and_stale_states():
    import os

    if not (dsn := os.environ.get('BASE2_HEALTH_RELEASE_TEST_DSN')):
        pytest.skip('requires the isolated PostgreSQL fixture with M2 migration 0037')
    import psycopg2

    with psycopg2.connect(dsn) as root, root.cursor() as cursor:
        for site, age in [('health-release-a', 1), ('health-release-b', 25)]:
            cursor.execute(
                """INSERT INTO sitecontent_tenantlifecyclestate
                   (id,site_id,state,owner_ref,configuration,revision,last_operation_id,
                    last_receipt_digest,created_at,updated_at)
                   VALUES (gen_random_uuid(),%s,'active','synthetic','{}',1,gen_random_uuid(),
                           repeat('0',64),NOW(),NOW())""",
                (site,),
            )
            cursor.execute(
                """INSERT INTO sitecontent_lcrelease
                   (release_id,site_id,base_generation,digest,manifest,created_by)
                   VALUES (gen_random_uuid(),%s,0,repeat('1',64),'{}',gen_random_uuid())
                   RETURNING release_id""",
                (site,),
            )
            release_id = cursor.fetchone()[0]
            cursor.execute(
                """INSERT INTO sitecontent_lcreleaseevidence
                   (evidence_id,site_id,release_id,artifact_digest,sequence,healthy,observed_at)
                   VALUES (gen_random_uuid(),%s,%s,repeat('2',64),1,true,NOW()-(%s*interval '1 hour'))
                   RETURNING evidence_id""",
                (site, release_id, age),
            )
            evidence_id = cursor.fetchone()[0]
            cursor.execute(
                """INSERT INTO sitecontent_lcreleaseapproval
                   (approval_id,site_id,release_id,expected_generation,evidence_id,mode,approved_by)
                   VALUES (gen_random_uuid(),%s,%s,0,%s,'publish',gen_random_uuid())
                   RETURNING approval_id""",
                (site, release_id, evidence_id),
            )
            approval_id = cursor.fetchone()[0]
            cursor.execute(
                """INSERT INTO sitecontent_lcreleasetransition
                   (site_id,generation,release_id,approval_id,mode,activated_by)
                   VALUES (%s,1,%s,%s,'publish',gen_random_uuid())""",
                (site, release_id, approval_id),
            )
            cursor.execute(
                """INSERT INTO sitecontent_lcreleasepointer
                   (site_id,generation,release_id,enabled) VALUES (%s,1,%s,true)""",
                (site, release_id),
            )

    @contextmanager
    def connect(*, tenant_id):
        with psycopg2.connect(dsn) as conn:
            with conn.cursor() as cur:
                cur.execute('SET LOCAL ROLE health_workspace')
                cur.execute("SELECT set_config('app.tenant_id', %s, true)", (tenant_id,))
            yield conn

    ready = read_release_signal('health-release-a', connect=connect)
    old = read_release_signal('health-release-b', connect=connect)
    assert ready.value.result == 'healthy' and old.value.result == 'stale'

    @contextmanager
    def confused_connection(*, tenant_id):
        with connect(tenant_id='health-release-b') as conn:
            yield conn

    assert read_release_signal('health-release-a', connect=confused_connection).value is None
