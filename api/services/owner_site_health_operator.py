"""Explicit local-only read/observe/prune seam, never mounted or scheduled."""

from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
import os
import re
from typing import Callable
from uuid import UUID

from api.repositories.owner_site_health import (
    ReleaseIdentity,
    prune_local_expired,
    record_local_catalog,
)
from api.security.tenant_context import canonical_tenant_id
from api.services.owner_site_health import ROUTE_LIMIT, Catalog, Route

_HASH = re.compile(r'[0-9a-f]{64}\Z')
_NAME = re.compile(r'[a-zA-Z0-9_][a-zA-Z0-9_-]{0,62}\Z')


class OperatorHealthError(ValueError):
    """Fixed outcomes only, no source body, connection string or credentials."""


@dataclass(frozen=True)
class LocalDatabaseRole:
    port: int
    database: str
    user: str
    password: str = field(repr=False)

    def __post_init__(self):
        if (
            type(self.port) is not int
            or not 1 <= self.port <= 65535
            or not isinstance(self.database, str)
            or not _NAME.fullmatch(self.database)
            or not isinstance(self.user, str)
            or not _NAME.fullmatch(self.user)
            or not isinstance(self.password, str)
        ):
            raise OperatorHealthError('site_health_local_database_invalid')

    @contextmanager
    def connect(self, *, tenant_id: str):
        import psycopg2

        # Structured parameters only. Neither DSNs, socket paths, client
        # addresses nor inherited host/service settings pick the destination.
        with closing(
            psycopg2.connect(
                host='127.0.0.1',
                hostaddr='127.0.0.1',
                port=self.port,
                dbname=self.database,
                user=self.user,
                password=self.password,
                connect_timeout=3,
                sslmode='disable',
                gssencmode='disable',
                options=(
                    '-c statement_timeout=5000 -c lock_timeout=2000 '
                    '-c idle_in_transaction_session_timeout=90000'
                ),
            )
        ) as connection:
            with connection.cursor() as cur:
                cur.execute(
                    'SELECT NOT (rolsuper OR rolcreatedb OR rolcreaterole OR rolbypassrls) '
                    'FROM pg_catalog.pg_roles WHERE rolname=current_user AND rolname=%s',
                    (self.user,),
                )
                if cur.fetchone() != (True,):
                    raise OperatorHealthError('site_health_restricted_role_required')
                cur.execute("SELECT set_config('app.tenant_id',%s,true)", (tenant_id,))
            yield connection


@dataclass(frozen=True)
class ExpectedHealthRelease:
    """Identity from the trusted selected profile and reviewed serving snapshot."""

    site_id: str
    generation: int
    release_id: UUID
    manifest_digest: str
    profile_digest: str

    def __post_init__(self):
        canonical_tenant_id(self.site_id)
        if (
            type(self.generation) is not int
            or not 1 <= self.generation < 2**63
            or not isinstance(self.release_id, UUID)
            or not isinstance(self.manifest_digest, str)
            or not _HASH.fullmatch(self.manifest_digest)
            or not isinstance(self.profile_digest, str)
            or not _HASH.fullmatch(self.profile_digest)
        ):
            raise OperatorHealthError('site_health_release_identity_invalid')


def active_catalog(state, expected: ExpectedHealthRelease) -> Catalog:
    """Use only catalog key fields written by M2; never interpret HTML or text."""
    if state.site_id != expected.site_id or state.mode != 'active' or state.snapshot is None:
        raise OperatorHealthError('site_health_release_not_active')
    snapshot = state.snapshot
    if (
        snapshot.site_id != expected.site_id
        or snapshot.generation != expected.generation
        or snapshot.release_id != expected.release_id
        or snapshot.digest != expected.manifest_digest
    ):
        raise OperatorHealthError('site_health_release_changed')
    manifest = snapshot.manifest.payload()
    if manifest.get('sourceRevisions', {}).get('site') != expected.profile_digest:
        raise OperatorHealthError('site_health_release_provenance_invalid')

    pages, redirects = manifest['pages'], manifest['redirects']
    if len(pages) + len(redirects) > ROUTE_LIMIT:
        # One bounded partial receipt rather than a potentially misleading green
        # sample. SQL/M2 validation has already bounded the source payload itself.
        return Catalog(expected.site_id, True, (Route('/', ()),), False)

    targets: dict[str, list[str]] = {key: [] for key in pages}
    targets.update({key: [record['targetPath']] for key, record in redirects.items()})
    # Navigation is shared; record it once on the home route, not 200 times.
    targets['/'].extend(item['path'] for item in manifest['navigation'])
    for path, options in manifest['metadata'].items():
        if options.get('canonicalPath'):
            targets[path].append(options['canonicalPath'])

    return Catalog(
        expected.site_id,
        True,
        tuple(Route(path, tuple(dict.fromkeys(links))) for path, links in targets.items()),
        True,
    )


def _read_bound_release(connection, site: str):
    # Integration checkout supplies M2. There is no fallback to a mock state.
    from api.repositories.lifecycle_release import SiteReleaseRepository

    @contextmanager
    def bound(*, tenant_id):
        if tenant_id != site:
            raise OperatorHealthError('site_health_release_tenant_mismatch')
        yield connection

    return SiteReleaseRepository(
        authorize=lambda *_args: False,
        connection=bound,
    ).public_state(site_id=site)


@dataclass(frozen=True)
class LocalHealthOperator:
    """Construct only in a trusted developer/operator process, not from an API."""

    read_role: LocalDatabaseRole
    writer_role: LocalDatabaseRole
    allow_site: Callable[[str], bool]

    def __post_init__(self):
        if (self.read_role.port, self.read_role.database) != (
            self.writer_role.port,
            self.writer_role.database,
        ) or self.read_role.user == self.writer_role.user:
            raise OperatorHealthError('site_health_separate_local_roles_required')

    def _admitted(self, site: str) -> bool:
        return (
            os.environ.get('ENV', 'development').strip().lower() in {'development', 'test'}
            and self.allow_site(site) is True
        )

    @contextmanager
    def _locked_site(self, site: str, authorize=None):
        if not self._admitted(site):
            raise OperatorHealthError('site_health_operator_not_admitted')
        with self.read_role.connect(tenant_id=site) as connection:
            if authorize is not None and not authorize(connection, site):
                raise OperatorHealthError('site_health_operator_not_admitted')
            with connection.cursor() as cur:
                # Match M2 lock order: member, pointer, serving state.
                cur.execute(
                    'SELECT site_id FROM public.sitecontent_lcreleasepointer '
                    'WHERE site_id=%s FOR SHARE',
                    (site,),
                )
                if cur.fetchone() != (site,):
                    raise OperatorHealthError('site_health_release_not_active')
                cur.execute(
                    'SELECT site_id FROM public.sitecontent_tenantlifecyclestate '
                    "WHERE site_id=%s AND state='active' FOR SHARE",
                    (site,),
                )
                if cur.fetchone() != (site,):
                    raise OperatorHealthError('site_health_release_not_active')
            yield _read_bound_release(connection, site)

    def _record(self, expected, state, clock):
        return record_local_catalog(
            expected.site_id,
            active_catalog(state, expected),
            opted_in=self._admitted,
            writer_connection=self.writer_role.connect,
            release=ReleaseIdentity(expected.generation, expected.manifest_digest),
            clock=clock,
        )

    def observe(
        self,
        expected: ExpectedHealthRelease,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> bool:
        with self._locked_site(expected.site_id) as state:
            return self._record(expected, state, clock)

    def observe_current(
        self,
        site: str,
        *,
        profile_digest: str,
        authorize: Callable[..., bool],
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> bool:
        """Derive expected identity inside the scoped transaction, not from the caller."""
        tenant = canonical_tenant_id(site)
        with self._locked_site(tenant, authorize=authorize) as state:
            if state.site_id != tenant or state.mode != 'active' or state.snapshot is None:
                raise OperatorHealthError('site_health_release_not_active')
            snap = state.snapshot
            expected = ExpectedHealthRelease(
                tenant, snap.generation, snap.release_id, snap.digest, profile_digest
            )
            return self._record(expected, state, clock)

    def prune_authorized(self, site: str, *, authorize: Callable[..., bool]) -> int:
        tenant = canonical_tenant_id(site)
        if not self._admitted(tenant):
            raise OperatorHealthError('site_health_operator_not_admitted')
        with self.read_role.connect(tenant_id=tenant) as connection:
            if not authorize(connection, tenant):
                raise OperatorHealthError('site_health_operator_not_admitted')
            # The authoritative membership row stays locked until scoped prune ends.
            return self.prune(tenant)

    def prune(self, site: str, *, clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> int:
        tenant = canonical_tenant_id(site)
        if not self._admitted(tenant):
            raise OperatorHealthError('site_health_operator_not_admitted')
        return prune_local_expired(tenant, writer_connection=self.writer_role.connect, clock=clock)
