"""Fixed, read-only Feature 126 signal adapters for the owner dashboard."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Callable, Literal, TypeGuard

from api.repositories.owner_site_health import (
    DeliverySignal,
    ReleaseIdentity,
    ReleaseSignal,
    build_read_adapter,
)
from api.security.tenant_context import canonical_tenant_id
from api.services.owner_site_health import RETAIN, Observation

RELEASE_EVIDENCE_FRESHNESS = timedelta(hours=24)
DELIVERY_SAMPLE_LIMIT = 200

# Workspace role already has scoped SELECT from M2. Fetch neither manifests nor
# release ids/actors: validate pointer and latest transition within one statement.
RELEASE_SUMMARY = """
SELECT p.site_id, p.enabled, ts.state='active', p.generation,
       t.generation=p.generation AND t.release_id=p.release_id AS history_consistent,
       e.healthy, e.observed_at, r.digest
FROM public.sitecontent_lcreleasepointer p
LEFT JOIN public.sitecontent_tenantlifecyclestate ts ON ts.site_id=p.site_id
LEFT JOIN public.sitecontent_lcrelease r ON r.site_id=p.site_id AND r.release_id=p.release_id
LEFT JOIN LATERAL (
    SELECT generation, release_id
    FROM public.sitecontent_lcreleasetransition t
    WHERE t.site_id=p.site_id
    ORDER BY t.generation DESC LIMIT 1
) t ON true
LEFT JOIN LATERAL (
    SELECT healthy, observed_at
    FROM public.sitecontent_lcreleaseevidence e
    WHERE e.site_id=p.site_id AND e.release_id=p.release_id
    ORDER BY e.sequence DESC LIMIT 1
) e ON true
WHERE p.site_id=%s
"""


def _now() -> datetime:
    return datetime.now(UTC)


def _workspace_connection(*, tenant_id):
    from api.db import workspace_db_conn

    return workspace_db_conn(tenant_id=tenant_id)


def _valid_time(value: datetime | None, *, now: datetime) -> TypeGuard[datetime]:
    return isinstance(value, datetime) and value.utcoffset() is not None and value <= now


def read_release_signal(
    site: str, *, connect=_workspace_connection, clock: Callable[[], datetime] = _now
) -> ReleaseSignal:
    """Use actual M2 state. Freshness matches M2's recorded-evidence window."""
    tenant = canonical_tenant_id(site)
    now = clock()
    with connect(tenant_id=tenant) as conn, conn.cursor() as cursor:
        cursor.execute(RELEASE_SUMMARY, (tenant,))
        row = cursor.fetchone()
    if not row:
        return ReleaseSignal(tenant, None)
    (
        actual_site,
        enabled,
        active_site,
        generation,
        consistent,
        healthy,
        observed_at,
        manifest_digest,
    ) = row
    if actual_site != tenant:
        raise ValueError('site_health_source_mismatch')
    if enabled is not True:
        return ReleaseSignal(tenant, Observation(now, 'disabled'))
    if active_site is False:
        return ReleaseSignal(tenant, Observation(now, 'disabled'))
    if active_site is not True or type(generation) is not int or generation <= 0:
        return ReleaseSignal(tenant, None)
    if consistent is not True:
        return ReleaseSignal(tenant, Observation(now, 'failed', 1))
    try:
        identity = ReleaseIdentity(generation, manifest_digest)
    except ValueError:
        return ReleaseSignal(tenant, None)
    if (
        type(healthy) is not bool
        or not _valid_time(observed_at, now=now)
        or now - observed_at > RETAIN
    ):
        return ReleaseSignal(tenant, None, identity)
    if now - observed_at > RELEASE_EVIDENCE_FRESHNESS:
        return ReleaseSignal(tenant, Observation(observed_at, 'stale'), identity)
    return ReleaseSignal(
        tenant,
        Observation(observed_at, 'healthy' if healthy else 'failed', 0 if healthy else 1),
        identity,
    )


DeliveryOutcome = Literal['queued', 'delivered', 'dead_letter']


@dataclass(frozen=True)
class RecordedDelivery:
    outcome: DeliveryOutcome
    attempts: int
    recorded_at: datetime
    delivered_at: datetime | None = None


@dataclass(frozen=True)
class DeliverySnapshot:
    """Supply only reviewed, tenant-scoped, redacted outcomes, never inbox rows."""

    site: str
    enabled: bool
    complete: bool
    records: tuple[RecordedDelivery, ...] = ()


def read_delivery_signal(
    site: str,
    *,
    read_snapshot: Callable[[str, int], DeliverySnapshot | None],
    clock: Callable[[], datetime] = _now,
) -> DeliverySignal | None:
    """Apply truthful outcome rules without enabling an adapter or reading PII."""
    tenant = canonical_tenant_id(site)
    snapshot = read_snapshot(tenant, DELIVERY_SAMPLE_LIMIT)
    if snapshot is None:
        return None
    if snapshot.site != tenant:
        raise ValueError('site_health_source_mismatch')
    if snapshot.enabled is not True:
        return DeliverySignal(tenant, False, None)

    now = clock()
    last = None
    good = failed = 0
    partial = not snapshot.complete or len(snapshot.records) > DELIVERY_SAMPLE_LIMIT
    for record in snapshot.records[:DELIVERY_SAMPLE_LIMIT]:
        # Queued or zero-attempt rows are not outcomes. In particular, intake
        # currently persists a disabled zero-attempt queue row on each submission.
        if type(record.attempts) is not int or record.attempts < 0:
            partial = True
            continue
        if record.attempts == 0:
            if record.outcome == 'delivered':
                partial = True
            continue
        if not _valid_time(record.recorded_at, now=now):
            partial = True
            continue
        if now - record.recorded_at > RETAIN:
            continue
        if record.outcome == 'dead_letter' and record.delivered_at is None:
            failed += 1
        elif (
            record.outcome == 'delivered'
            and _valid_time(record.delivered_at, now=record.recorded_at)
            and record.delivered_at >= now - RETAIN
        ):
            good += 1
        else:
            partial = True
            continue
        if last is None or record.recorded_at > last:
            last = record.recorded_at

    if partial:
        result = Observation(last or now, 'partial', failed)
    elif failed and last is not None:
        result = Observation(last, 'failed', failed)
    elif good and last is not None:
        result = Observation(last, 'healthy')
    else:
        result = None
    return DeliverySignal(tenant, True, result)


def build_lifecycle_health_source(
    *,
    opted_in: Callable[[str], bool],
    delivery_snapshot: Callable[[str, int], DeliverySnapshot | None],
):
    """Available for future opt-in integration; does not mount a route or job."""
    return build_read_adapter(
        opted_in=opted_in,
        release_source=read_release_signal,
        delivery_source=lambda site: read_delivery_signal(site, read_snapshot=delivery_snapshot),
    )
