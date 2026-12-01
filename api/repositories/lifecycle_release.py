"""Durable, non-provider site publication behind an explicitly enabled site."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from uuid import UUID, uuid4

from api.security.tenant_context import canonical_tenant_id
from api.services.lifecycle_release import (
    ActiveSiteRelease,
    ReleaseError,
    ReleaseManifest,
    ReleaseServingState,
    digest,
)
from api.services.lifecycle_release_capture import (
    CaptureSelection,
    PublishedSiteSource,
    VerifiedReleaseReport,
    build_captured_manifest,
    verified_health,
)

READ = 'content-workspace.read'
WRITE = 'content-workspace.write'
PUBLISH = 'content-workspace.publish'
ROLLBACK = 'operations.recover'
EVIDENCE = 'release.evidence.verify'
AVAILABILITY = 'site_release_not_found'
CONFLICT = 'site_release_stale'

_SCOPES = frozenset({'publish', 'rollback'})


def _require_types(release_id: UUID, generation: int) -> None:
    if (
        not isinstance(release_id, UUID)
        or type(generation) is not int
        or not 0 <= generation < 2**63 - 1
    ):
        raise ReleaseError('site_release_input_invalid')


def _mode_permission(mode: str) -> str:
    if not isinstance(mode, str) or mode not in _SCOPES:
        raise ReleaseError('site_release_mode_invalid')
    return PUBLISH if mode == 'publish' else ROLLBACK


class SiteReleaseRepository:
    """Only trusted adapters may call mutators; don’t expose generic manifest or evidence writes.

    Authorize must verify fresh site membership and the requested permission
    using the transaction cursor (as appropriate to the proof). For evidence,
    cross-site isolation and a separately authenticated attestation authority are
    mandatory; a signed-in editor/owner cannot assert a check passed.
    """

    def __init__(
        self,
        *,
        authorize: Callable[[Any, str, UUID, str], bool],
        connection: Callable | None = None,
    ):
        self.authorize = authorize
        if connection is None:
            from api.db import workspace_db_conn

            connection = workspace_db_conn
        self.connection = connection

    def _allow(self, cursor, site: str, actor: UUID, permission: str) -> None:
        if (
            not isinstance(actor, UUID)
            or self.authorize(cursor, site, actor, permission) is not True
        ):
            raise ReleaseError(AVAILABILITY)

    def _locked(self, cursor, site: str, actor: UUID, permission: str) -> tuple[int, UUID | None]:
        # No auth bypass for an absent, disabled or cross-site resource.
        self._allow(cursor, site, actor, permission)
        cursor.execute(
            """SELECT p.generation,p.release_id
               FROM public.sitecontent_lcreleasepointer p
               JOIN public.sitecontent_tenantlifecyclestate ts ON ts.site_id=p.site_id
               WHERE p.site_id=%s AND p.enabled AND ts.state='active'
               FOR UPDATE OF p FOR SHARE OF ts""",
            (site,),
        )
        pointer = cursor.fetchone()
        if not pointer:
            raise ReleaseError(AVAILABILITY)
        self._allow(cursor, site, actor, permission)
        return pointer[0], UUID(str(pointer[1])) if pointer[1] else None

    @staticmethod
    def _candidate(cursor, site: str, release_id: UUID, expected_digest: str | None = None):
        cursor.execute(
            'SELECT base_generation,digest,manifest FROM public.sitecontent_lcrelease '
            'WHERE site_id=%s AND release_id=%s',
            (site, str(release_id)),
        )
        row = cursor.fetchone()
        if not row:
            raise ReleaseError(AVAILABILITY)
        if expected_digest is not None and digest(expected_digest) != row[1]:
            raise ReleaseError(CONFLICT)
        return row[0], ReleaseManifest.from_stored(row[2], row[1])

    @staticmethod
    def _latest_evidence(cursor, site: str, release_id: UUID) -> UUID:
        cursor.execute(
            "SELECT evidence_id, healthy AND observed_at >= clock_timestamp() - interval '24 hours' "
            'FROM public.sitecontent_lcreleaseevidence WHERE site_id=%s AND release_id=%s '
            'ORDER BY sequence DESC LIMIT 1',
            (site, str(release_id)),
        )
        evidence = cursor.fetchone()
        if not evidence or not evidence[1]:
            raise ReleaseError('site_release_evidence_required')
        return UUID(str(evidence[0]))

    @staticmethod
    def _eligible(cursor, site, release_id, active_id, base_generation, generation, mode):
        if release_id == active_id or (mode == 'publish' and base_generation != generation):
            raise ReleaseError(CONFLICT)
        if mode == 'rollback':
            cursor.execute(
                'SELECT 1 FROM public.sitecontent_lcreleasetransition '
                'WHERE site_id=%s AND release_id=%s LIMIT 1',
                (site, str(release_id)),
            )
            if not cursor.fetchone():
                raise ReleaseError('site_release_rollback_unavailable')

    def capture_release(
        self,
        *,
        site_id: str,
        actor: UUID,
        expected_generation: int,
        selection: CaptureSelection,
        source: Callable[[Any, str, CaptureSelection], PublishedSiteSource],
    ) -> UUID:
        """Read authoritative current data and store the validated result atomically.

        Source is an application-owned callback. It must obtain a single consistent
        snapshot or lock selected revision rows on the supplied cursor; it must not
        use another database session, expose drafts, or perform provider actions.
        The selection comes from a trusted release builder, not a request body.
        """
        site = canonical_tenant_id(site_id)
        proposed = uuid4()
        _require_types(proposed, expected_generation)
        with self.connection(tenant_id=site) as conn, conn.cursor() as cursor:
            generation, _ = self._locked(cursor, site, actor, WRITE)
            if generation != expected_generation:
                raise ReleaseError(CONFLICT)
            if not isinstance(selection, CaptureSelection) or selection.site_id != site:
                raise ReleaseError(AVAILABILITY)
            report = source(cursor, site, selection)
            manifest = build_captured_manifest(site_id=site, selection=selection, source=report)
            self._allow(cursor, site, actor, WRITE)
            release_id = self._store(cursor, site, actor, generation, proposed, manifest)
            conn.commit()
            return release_id

    @staticmethod
    def _store(cursor, site, actor, generation, proposed, manifest):
        cursor.execute(
            """INSERT INTO public.sitecontent_lcrelease
              (release_id,site_id,base_generation,digest,manifest,created_by)
              VALUES (%s,%s,%s,%s,%s::jsonb,%s)
              ON CONFLICT (site_id,base_generation,digest) DO NOTHING RETURNING release_id""",
            (
                str(proposed),
                site,
                generation,
                manifest.digest,
                manifest.canonical.decode(),
                str(actor),
            ),
        )
        recorded = cursor.fetchone()
        if not recorded:
            cursor.execute(
                'SELECT release_id FROM public.sitecontent_lcrelease WHERE site_id=%s '
                'AND base_generation=%s AND digest=%s',
                (site, generation, manifest.digest),
            )
            recorded = cursor.fetchone()
        if not recorded:
            raise ReleaseError(CONFLICT)
        return UUID(str(recorded[0]))

    def review(self, *, site_id: str, actor: UUID, release_id: UUID) -> dict:
        site = canonical_tenant_id(site_id)
        _require_types(release_id, 0)
        with self.connection(tenant_id=site) as conn, conn.cursor() as cursor:
            generation, active_id = self._locked(cursor, site, actor, READ)
            base, manifest = self._candidate(cursor, site, release_id)
            before = self._candidate(cursor, site, active_id)[1] if active_id else None
            cursor.execute(
                """SELECT healthy,observed_at,
                          observed_at >= clock_timestamp() - interval '24 hours'
                   FROM public.sitecontent_lcreleaseevidence
                   WHERE site_id=%s AND release_id=%s ORDER BY sequence DESC LIMIT 1""",
                (site, str(release_id)),
            )
            state = cursor.fetchone()
            if state is None:
                evidence = {'status': 'pending', 'checkedAt': None, 'action': 'run_checks'}
            elif not state[2]:
                evidence = {
                    'status': 'stale',
                    'checkedAt': state[1].isoformat(),
                    'action': 'rerun_checks',
                }
            elif not state[0]:
                evidence = {
                    'status': 'failed',
                    'checkedAt': state[1].isoformat(),
                    'action': 'fix_and_rerun',
                }
            else:
                evidence = {
                    'status': 'healthy',
                    'checkedAt': state[1].isoformat(),
                    'action': 'review_approval',
                }
            return {
                'releaseId': str(release_id),
                'digest': manifest.digest,
                'baseGeneration': base,
                'currentGeneration': generation,
                'changes': manifest.diff(before),
                'evidence': evidence,
            }

    def accept_evidence(
        self,
        *,
        site_id: str,
        verifier: UUID,
        release_id: UUID,
        manifest_digest: str,
        artifact_digest: str,
        resolve: Callable[[Any, str, UUID, str, str], VerifiedReleaseReport],
    ) -> UUID:
        """Ingest only an artifact independently admitted by a trusted resolver.

        Resolve from a known authority already authenticated and explicitly bound
        to the verified candidate and artifact bytes. A health flag or raw report
        from the request is not accepted.
        """
        site = canonical_tenant_id(site_id)
        _require_types(release_id, 0)
        digest(manifest_digest)
        digest(artifact_digest)
        with self.connection(tenant_id=site) as conn, conn.cursor() as cursor:
            self._locked(cursor, site, verifier, EVIDENCE)
            self._candidate(cursor, site, release_id, manifest_digest)
            report = resolve(cursor, site, release_id, manifest_digest, artifact_digest)
            healthy = verified_health(
                report,
                site_id=site,
                release_id=release_id,
                manifest_digest=manifest_digest,
                artifact_digest=artifact_digest,
            )
            self._allow(cursor, site, verifier, EVIDENCE)
            evidence_id = self._record_evidence(
                cursor, site, release_id, artifact_digest, healthy, report.completed_at
            )
            conn.commit()
            return evidence_id

    @staticmethod
    def _record_evidence(cursor, site, release_id, artifact_digest, healthy, completed_at):
        cursor.execute(
            'SELECT evidence_id, healthy, observed_at FROM public.sitecontent_lcreleaseevidence '
            'WHERE site_id=%s AND release_id=%s AND artifact_digest=%s',
            (site, str(release_id), artifact_digest),
        )
        prior = cursor.fetchone()
        if prior:
            if prior[1] is not healthy or prior[2] != completed_at:
                raise ReleaseError(CONFLICT)
            return UUID(str(prior[0]))
        cursor.execute(
            """SELECT %s::timestamptz BETWEEN greatest(created_at, clock_timestamp()-interval '24 hours')
                                               AND clock_timestamp()
               FROM public.sitecontent_lcrelease WHERE site_id=%s AND release_id=%s""",
            (completed_at, site, str(release_id)),
        )
        timely = cursor.fetchone()
        if not timely or timely[0] is not True:
            raise ReleaseError('site_release_evidence_invalid')
        cursor.execute(
            """SELECT observed_at FROM public.sitecontent_lcreleaseevidence
               WHERE site_id=%s AND release_id=%s ORDER BY sequence DESC LIMIT 1""",
            (site, str(release_id)),
        )
        last = cursor.fetchone()
        if last and completed_at <= last[0]:
            raise ReleaseError('site_release_evidence_stale')
        evidence_id = uuid4()
        cursor.execute(
            """INSERT INTO public.sitecontent_lcreleaseevidence
               (evidence_id,site_id,release_id,artifact_digest,sequence,healthy,observed_at)
               SELECT %s,%s,%s,%s,COALESCE(MAX(sequence),0)+1,%s,%s
               FROM public.sitecontent_lcreleaseevidence
               WHERE site_id=%s AND release_id=%s""",
            (
                str(evidence_id),
                site,
                str(release_id),
                artifact_digest,
                healthy,
                completed_at,
                site,
                str(release_id),
            ),
        )
        return evidence_id

    def approve(
        self,
        *,
        site_id: str,
        actor: UUID,
        release_id: UUID,
        manifest_digest: str,
        mode: str,
        expected_generation: int,
    ) -> UUID:
        site = canonical_tenant_id(site_id)
        permission = _mode_permission(mode)
        _require_types(release_id, expected_generation)
        digest(manifest_digest)
        with self.connection(tenant_id=site) as conn, conn.cursor() as cursor:
            generation, active_id = self._locked(cursor, site, actor, permission)
            if generation != expected_generation:
                raise ReleaseError(CONFLICT)
            base, _ = self._candidate(cursor, site, release_id, manifest_digest)
            self._eligible(cursor, site, release_id, active_id, base, generation, mode)
            evidence = self._latest_evidence(cursor, site, release_id)
            approval = uuid4()
            cursor.execute(
                """INSERT INTO public.sitecontent_lcreleaseapproval
                  (approval_id,site_id,release_id,expected_generation,evidence_id,mode,approved_by)
                  VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                (
                    str(approval),
                    site,
                    str(release_id),
                    expected_generation,
                    str(evidence),
                    mode,
                    str(actor),
                ),
            )
            conn.commit()
            return approval

    def revoke(self, *, site_id: str, actor: UUID, approval_id: UUID, mode: str) -> None:
        site = canonical_tenant_id(site_id)
        _require_types(approval_id, 0)
        permission = _mode_permission(mode)
        with self.connection(tenant_id=site) as conn, conn.cursor() as cursor:
            self._locked(cursor, site, actor, permission)
            cursor.execute(
                'SELECT 1 FROM public.sitecontent_lcreleaseapproval '
                'WHERE site_id=%s AND approval_id=%s AND mode=%s',
                (site, str(approval_id), mode),
            )
            if not cursor.fetchone():
                raise ReleaseError(AVAILABILITY)
            cursor.execute(
                """INSERT INTO public.sitecontent_lcreleaserevocation (site_id,approval_id,revoked_by)
                   VALUES (%s,%s,%s) ON CONFLICT (approval_id) DO NOTHING""",
                (site, str(approval_id), str(actor)),
            )
            conn.commit()

    def activate(
        self,
        *,
        site_id: str,
        actor: UUID,
        release_id: UUID,
        approval_id: UUID,
        manifest_digest: str,
        mode: str,
        expected_generation: int,
    ) -> ActiveSiteRelease:
        site = canonical_tenant_id(site_id)
        permission = _mode_permission(mode)
        _require_types(release_id, expected_generation)
        _require_types(approval_id, 0)
        digest(manifest_digest)
        with self.connection(tenant_id=site) as conn, conn.cursor() as cursor:
            generation, active = self._locked(cursor, site, actor, permission)
            if generation != expected_generation:
                raise ReleaseError(CONFLICT)
            base, manifest = self._candidate(cursor, site, release_id, manifest_digest)
            self._eligible(cursor, site, release_id, active, base, generation, mode)
            evidence = self._latest_evidence(cursor, site, release_id)
            cursor.execute(
                """SELECT a.approved_by FROM public.sitecontent_lcreleaseapproval a
                   WHERE a.site_id=%s AND a.approval_id=%s AND a.release_id=%s
                     AND a.expected_generation=%s AND a.evidence_id=%s AND a.mode=%s
                     AND a.issued_at >= clock_timestamp() - interval '1 hour'
                     AND NOT EXISTS (SELECT 1 FROM public.sitecontent_lcreleaserevocation r
                       WHERE r.site_id=a.site_id AND r.approval_id=a.approval_id)
                     AND NOT EXISTS (SELECT 1 FROM public.sitecontent_lcreleasetransition t
                       WHERE t.site_id=a.site_id AND t.approval_id=a.approval_id)""",
                (site, str(approval_id), str(release_id), generation, str(evidence), mode),
            )
            approved = cursor.fetchone()
            if not approved:
                raise ReleaseError('site_release_approval_required')
            self._allow(cursor, site, UUID(str(approved[0])), permission)
            self._allow(cursor, site, actor, permission)
            cursor.execute(
                """UPDATE public.sitecontent_lcreleasepointer SET generation=generation+1, release_id=%s
                   WHERE site_id=%s AND generation=%s AND enabled RETURNING generation""",
                (str(release_id), site, generation),
            )
            updated = cursor.fetchone()
            if not updated:
                raise ReleaseError(CONFLICT)
            cursor.execute(
                """INSERT INTO public.sitecontent_lcreleasetransition
                    (site_id,generation,release_id,previous_release_id,approval_id,mode,activated_by)
                   VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                (
                    site,
                    updated[0],
                    str(release_id),
                    str(active) if active else None,
                    str(approval_id),
                    mode,
                    str(actor),
                ),
            )
            conn.commit()
            return ActiveSiteRelease(site, updated[0], release_id, manifest)

    def public_state(self, *, site_id: str) -> ReleaseServingState:
        """Read pointer, serving eligibility and matching manifest in one statement."""
        site = canonical_tenant_id(site_id)
        with self.connection(tenant_id=site) as conn, conn.cursor() as cursor:
            cursor.execute(
                """SELECT p.enabled,p.generation,p.release_id,r.digest,r.manifest,ts.state
                   FROM public.sitecontent_lcreleasepointer p
                   LEFT JOIN public.sitecontent_tenantlifecyclestate ts ON ts.site_id=p.site_id
                   LEFT JOIN public.sitecontent_lcrelease r
                     ON r.site_id=p.site_id AND r.release_id=p.release_id
                   WHERE p.site_id=%s""",
                (site,),
            )
            row = cursor.fetchone()
        if row is None:
            return ReleaseServingState(site, 'legacy')
        enabled, generation, release_id, exact_digest, manifest, lifecycle = row
        if lifecycle != 'active':
            return ReleaseServingState(site, 'unavailable')
        if enabled is False:
            return ReleaseServingState(site, 'legacy')
        if enabled is not True or type(generation) is not int or generation <= 0:
            return ReleaseServingState(site, 'unavailable')
        try:
            active = ActiveSiteRelease(
                site,
                generation,
                UUID(str(release_id)),
                ReleaseManifest.from_stored(manifest, exact_digest),
            )
        except ValueError:
            return ReleaseServingState(site, 'unavailable')
        return ReleaseServingState(site, 'active', active)

    def active(self, *, site_id: str) -> ActiveSiteRelease | None:
        """Internal convenience; public dispatch must retain the legacy/unavailable distinction."""
        return self.public_state(site_id=site_id).snapshot

    def history(self, *, site_id: str, actor: UUID, limit: int = 25) -> tuple[dict, ...]:
        site = canonical_tenant_id(site_id)
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ReleaseError('site_release_input_invalid')
        with self.connection(tenant_id=site) as conn, conn.cursor() as cursor:
            self._allow(cursor, site, actor, READ)
            cursor.execute(
                """SELECT generation,release_id,previous_release_id,mode,activated_at
                   FROM public.sitecontent_lcreleasetransition WHERE site_id=%s
                   ORDER BY generation DESC LIMIT %s""",
                (site, limit),
            )
            return tuple(
                {
                    'generation': row[0],
                    'releaseId': str(row[1]),
                    'previousReleaseId': str(row[2]) if row[2] else None,
                    'mode': row[3],
                    'activatedAt': row[4].isoformat(),
                }
                for row in cursor.fetchall()
            )
