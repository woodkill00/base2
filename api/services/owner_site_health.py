"""Redacted site-health projections; the catalog is internal data, not a fetch list."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import re
from time import monotonic
from typing import Callable, Literal

ROUTE_LIMIT = 200
LINK_LIMIT = 50
SCAN_TIMEOUT = 60
SCAN_INTERVAL = timedelta(minutes=15)
LINK_FRESHNESS = timedelta(minutes=45)
RETAIN = timedelta(days=30)
CheckState = Literal['disabled', 'unknown', 'healthy', 'failed', 'stale', 'partial']
_KIND = Literal['release', 'delivery', 'links']
_PATH = re.compile(r'/(?:[a-z0-9_-]+(?:/[a-z0-9_-]+)*)?', re.ASCII)


def _approved_public_path(value: str) -> bool:
    return isinstance(value, str) and len(value) <= 160 and _PATH.fullmatch(value) is not None


@dataclass(frozen=True)
class Observation:
    observed_at: datetime
    result: CheckState
    count: int = 0
    paths: tuple[str, ...] = ()


@dataclass(frozen=True)
class Evidence:
    site: str
    enabled: bool
    releases: Observation | None = None
    deliveries_enabled: bool | None = False
    deliveries: Observation | None = None
    links: Observation | None = None


@dataclass(frozen=True)
class Route:
    path: str
    targets: tuple[str, ...]


@dataclass(frozen=True)
class Catalog:
    site: str
    approved: bool
    routes: tuple[Route, ...]
    complete: bool


@dataclass(frozen=True)
class Check:
    kind: _KIND
    source: str
    state: CheckState
    observed_at: datetime | None
    failure_count: int | None
    action: str
    affected_routes: tuple[str, ...]


@dataclass(frozen=True)
class Health:
    schema_version: Literal[1]
    checks: tuple[Check, ...]


def scan_catalog(
    site: str, catalog: Catalog, observed_at: datetime, *, clock: Callable[[], float] = monotonic
) -> Observation:
    """Use canonical paths from a pre-redacted committed catalog; never use network I/O.

    Missing targets are proven only against a full inventory. Bounds or incomplete
    inventories carry PARTIAL, not a deceptively green or false-positive result.
    """
    if catalog.site != site:
        return Observation(observed_at, 'unknown')
    if not catalog.approved:
        return Observation(observed_at, 'disabled')
    if not catalog.routes:
        return Observation(observed_at, 'unknown')
    deadline = clock() + SCAN_TIMEOUT
    paths: set[str] = set()
    partial = len(catalog.routes) > ROUTE_LIMIT or not catalog.complete
    routes = catalog.routes[:ROUTE_LIMIT]
    for route in routes:
        if clock() >= deadline:
            return Observation(observed_at, 'partial')
        if not _approved_public_path(route.path) or route.path in paths:
            partial = True
        else:
            paths.add(route.path)
    if partial:
        return Observation(observed_at, 'partial')
    broken_sources: set[str] = set()
    count = 0
    for route in routes:
        if len(route.targets) > LINK_LIMIT:
            partial = True
        for target in dict.fromkeys(route.targets[:LINK_LIMIT]):
            if clock() >= deadline:
                return Observation(observed_at, 'partial', count, tuple(sorted(broken_sources)))
            if _approved_public_path(target):
                if target not in paths:
                    broken_sources.add(route.path)
                    count += 1
            elif target.startswith('/') and not target.startswith('//'):
                partial = True
    state: CheckState = 'partial' if partial else 'failed' if count else 'healthy'
    return Observation(observed_at, state, count, tuple(sorted(broken_sources)))


def due(last: datetime | None, now: datetime) -> bool:
    """Integration entrypoint for an opt-in job, not an active scheduler."""
    return last is None or now >= last + SCAN_INTERVAL


_SOURCES = {
    'release': 'release_state',
    'delivery': 'recorded_delivery_attempts',
    'links': 'approved_public_route_catalog',
}
_ACTIONS = {
    'disabled': 'none',
    'unknown': 'check_evidence',
    'healthy': 'none',
    'failed': 'review_issue',
    'partial': 'review_partial',
    'stale': 'wait_for_next_check',
}


def _check(kind: _KIND, enabled: bool, receipt: Observation | None, now: datetime) -> Check:
    state: CheckState = 'disabled' if not enabled else 'unknown'
    when, count = None, None
    affected: tuple[str, ...] = ()
    if enabled and receipt is not None and receipt.observed_at.tzinfo is not None:
        timestamp = receipt.observed_at.astimezone(UTC)
        if now - RETAIN <= timestamp <= now and receipt.result in _ACTIONS:
            state = receipt.result
            when = timestamp
            if (
                kind == 'links'
                and state in ('healthy', 'partial', 'failed')
                and now - when > LINK_FRESHNESS
            ):
                state = 'stale'
            if receipt.result in ('healthy', 'partial', 'failed') and type(receipt.count) is int:
                count = min(max(receipt.count, 0), ROUTE_LIMIT * LINK_LIMIT)
                if kind == 'links' and receipt.result in ('failed', 'partial') and count:
                    affected = tuple(
                        sorted({p for p in receipt.paths[:ROUTE_LIMIT] if _approved_public_path(p)})
                    )
    return Check(kind, _SOURCES[kind], state, when, count, _ACTIONS[state], affected)


def project(evidence: Evidence, now: datetime) -> Health:
    return Health(
        1,
        (
            _check('release', evidence.enabled, evidence.releases, now),
            _check(
                'delivery',
                evidence.enabled and evidence.deliveries_enabled is not False,
                evidence.deliveries,
                now,
            ),
            _check('links', evidence.enabled, evidence.links, now),
        ),
    )
