"""Read-only runtime projection and explicit, unscheduled local observation port."""

from dataclasses import dataclass
from datetime import UTC, datetime
import json
import re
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
class ReleaseIdentity:
    generation: int
    manifest_digest: str

    def __post_init__(self):
        if (
            type(self.generation) is not int
            or not 1 <= self.generation < 2**63
            or not isinstance(self.manifest_digest, str)
            or not re.fullmatch('[0-9a-f]{64}', self.manifest_digest)
        ):
            raise ValueError('site_health_release_identity_invalid')


@dataclass(frozen=True)
class ReleaseSignal:
    site: str
    value: Observation | None
    identity: ReleaseIdentity | None = None


@dataclass(frozen=True)
class DeliverySignal:
    site: str
    enabled: bool
    value: Observation | None


@dataclass(frozen=True)
class LinkSignal:
    site: str
    value: Observation | None
    identity: ReleaseIdentity | None = None


def read_latest(
    site: str,
    *,
    expected_release: ReleaseIdentity | None = None,
    connect=_runtime_connection,
    clock=lambda: datetime.now(UTC),
):
    tenant = canonical_tenant_id(site)
    if not isinstance(expected_release, ReleaseIdentity):
        return None
    now = clock()
    with connect(tenant_id=tenant) as conn, conn.cursor() as cur:
        cur.execute(
            f'SELECT observed_at,status,failure_count,affected_routes FROM {TABLE} '
            'WHERE site_id=%s AND observed_at BETWEEN %s AND %s '
            'AND release_generation=%s AND release_manifest_digest=%s',
            (
                tenant,
                now - RETAIN,
                now,
                expected_release.generation,
                expected_release.manifest_digest,
            ),
        )
        row = cur.fetchone()
    return Observation(row[0], row[1], row[2], tuple(row[3])) if row else None


def build_read_adapter(
    *,
    opted_in: Callable[[str], bool],
    release_source: Callable[[str], ReleaseSignal | None],
    delivery_source: Callable[[str], DeliverySignal | None],
    link_source: Callable[[str], LinkSignal | None] | None = None,
    bound_links: Callable[..., Observation | None] = read_latest,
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
        identity = release.identity if release else None
        if link_source is not None:
            links = link_source(tenant)
        else:
            links = LinkSignal(
                tenant,
                bound_links(tenant, expected_release=identity) if identity else None,
                identity,
            )
        if links and links.site != tenant:
            raise ValueError('site_health_source_mismatch')

        release_value = release.value if release else None
        link_value = links.value if links and identity and links.identity == identity else None
        if identity is not None:
            # Release and catalog use different least-privilege connections. A
            # publish, rollback, or disable can happen during the catalog read.
            # Confirm after reading the receipt; do not retry into a new version
            # or report the prior generation as current. This is not a DB lock.
            try:
                confirmed = release_source(tenant)
            except Exception:
                confirmed = None
            if (
                not isinstance(confirmed, ReleaseSignal)
                or confirmed.site != tenant
                or confirmed.identity != identity
            ):
                release_value = link_value = None
            else:
                release_value = confirmed.value
        elif release_value and release_value.result not in ('failed', 'disabled'):
            # A conservative failure/disabled state can exist without an
            # active pointer. Positive health evidence cannot.
            release_value = None
        return Evidence(
            tenant,
            True,
            releases=release_value,
            deliveries_enabled=delivery.enabled if delivery else None,
            deliveries=delivery.value if delivery and delivery.enabled else None,
            links=link_value,
        )

    return read


def record_local_catalog(
    site: str,
    catalog: Catalog,
    *,
    opted_in: Callable[[str], bool],
    writer_connection,
    release: ReleaseIdentity,
    clock=lambda: datetime.now(UTC),
) -> bool:
    """Explicit trusted offline operation; no writer is configured by default."""
    tenant = canonical_tenant_id(site)
    if (
        not isinstance(release, ReleaseIdentity)
        or catalog.site != tenant
        or not catalog.approved
        or not opted_in(tenant)
    ):
        return False
    receipt = scan_catalog(tenant, catalog, clock())
    if not opted_in(tenant):
        return False
    with writer_connection(tenant_id=tenant) as conn, conn, conn.cursor() as cur:
        cur.execute(
            f'INSERT INTO {TABLE} (site_id,observed_at,status,failure_count,affected_routes,'
            'release_generation,release_manifest_digest) '
            'VALUES (%s,%s,%s,%s,%s::jsonb,%s,%s) ON CONFLICT (site_id) DO UPDATE SET '
            'observed_at=EXCLUDED.observed_at,status=EXCLUDED.status,'
            'failure_count=EXCLUDED.failure_count,affected_routes=EXCLUDED.affected_routes,'
            'release_generation=EXCLUDED.release_generation,'
            'release_manifest_digest=EXCLUDED.release_manifest_digest '
            f'WHERE EXCLUDED.observed_at >= {TABLE}.observed_at + %s',
            (
                tenant,
                receipt.observed_at,
                receipt.result,
                min(receipt.count, ROUTE_LIMIT * LINK_LIMIT),
                json.dumps(receipt.paths),
                release.generation,
                release.manifest_digest,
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
