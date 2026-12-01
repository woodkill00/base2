"""Read-only runtime projection and explicit, unscheduled local observation port."""

from dataclasses import dataclass
from datetime import UTC, datetime
import json
from typing import Callable

from api.security.tenant_context import canonical_tenant_id
from api.services.owner_site_health import (
    LINK_LIMIT,
    RETAIN,
    ROUTE_LIMIT,
    SCAN_INTERVAL,
    Catalog,
    Evidence,
    Observation,
    scan_catalog,
)

TABLE = 'public.sitecontent_ownersitehealthobservation'


def _runtime_connection(*, tenant_id):
    from api.db import db_conn

    return db_conn(tenant_id=tenant_id, readonly=True)


@dataclass(frozen=True)
class ReleaseSignal:
    site: str
    value: Observation | None


@dataclass(frozen=True)
class DeliverySignal:
    site: str
    enabled: bool
    value: Observation | None


@dataclass(frozen=True)
class LinkSignal:
    site: str
    value: Observation | None


def read_latest(site: str, *, connect=_runtime_connection, clock=lambda: datetime.now(UTC)):
    tenant = canonical_tenant_id(site)
    now = clock()
    with connect(tenant_id=tenant) as conn, conn.cursor() as cur:
        cur.execute(
            f'SELECT observed_at,status,failure_count,affected_routes FROM {TABLE} '
            'WHERE site_id=%s AND observed_at BETWEEN %s AND %s',
            (tenant, now - RETAIN, now),
        )
        row = cur.fetchone()
    return Observation(row[0], row[1], row[2], tuple(row[3])) if row else None


def _stored_links(site: str) -> LinkSignal:
    return LinkSignal(site, read_latest(site))


def build_read_adapter(
    *,
    opted_in: Callable[[str], bool],
    release_source: Callable[[str], ReleaseSignal | None],
    delivery_source: Callable[[str], DeliverySignal | None],
    link_source: Callable[[str], LinkSignal | None] = _stored_links,
):
    """Use typed site-bound signals; disconnected sources remain unknown/disabled."""

    def read(site: str) -> Evidence:
        tenant = canonical_tenant_id(site)
        if not opted_in(tenant):
            return Evidence(tenant, False)
        release = release_source(tenant)
        delivery = delivery_source(tenant)
        if (release and release.site != tenant) or (delivery and delivery.site != tenant):
            raise ValueError('site_health_source_mismatch')
        links = link_source(tenant)
        if links and links.site != tenant:
            raise ValueError('site_health_source_mismatch')
        return Evidence(
            tenant,
            True,
            releases=release.value if release else None,
            deliveries_enabled=delivery.enabled if delivery else None,
            deliveries=delivery.value if delivery and delivery.enabled else None,
            links=links.value if links else None,
        )

    return read


def record_local_catalog(
    site: str,
    catalog: Catalog,
    *,
    opted_in: Callable[[str], bool],
    writer_connection,
    clock=lambda: datetime.now(UTC),
) -> bool:
    """Explicit trusted offline operation; no writer is configured by default."""
    tenant = canonical_tenant_id(site)
    if catalog.site != tenant or not catalog.approved or not opted_in(tenant):
        return False
    receipt = scan_catalog(tenant, catalog, clock())
    if not opted_in(tenant):
        return False
    with writer_connection(tenant_id=tenant) as conn, conn, conn.cursor() as cur:
        cur.execute(
            f'INSERT INTO {TABLE} (site_id,observed_at,status,failure_count,affected_routes) '
            'VALUES (%s,%s,%s,%s,%s::jsonb) ON CONFLICT (site_id) DO UPDATE SET '
            'observed_at=EXCLUDED.observed_at,status=EXCLUDED.status,'
            'failure_count=EXCLUDED.failure_count,affected_routes=EXCLUDED.affected_routes '
            f'WHERE EXCLUDED.observed_at >= {TABLE}.observed_at + %s',
            (
                tenant,
                receipt.observed_at,
                receipt.result,
                min(receipt.count, ROUTE_LIMIT * LINK_LIMIT),
                json.dumps(receipt.paths),
                SCAN_INTERVAL,
            ),
        )
        return cur.rowcount == 1


def prune_local_expired(site: str, *, writer_connection, clock=lambda: datetime.now(UTC)) -> int:
    """Explicit one-site retention maintenance, using the restricted local port."""
    tenant = canonical_tenant_id(site)
    with writer_connection(tenant_id=tenant) as conn, conn, conn.cursor() as cur:
        cur.execute(
            f'DELETE FROM {TABLE} WHERE site_id=%s AND observed_at<%s',
            (tenant, clock() - RETAIN),
        )
        return cur.rowcount
