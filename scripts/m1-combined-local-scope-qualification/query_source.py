"""Dormant single-snapshot scoped local-preview identity reference, synthetic only.

No request mounting, authorizer, schema installation, token, grant, role output,
browser proof or worker trust. Never expose the result to the browser. The
connection and opaque handles belong to a future reviewed local-only enclave.
"""
from __future__ import annotations
from dataclasses import dataclass
from typing import Literal
from uuid import UUID
from canonical_component import ScopedPins, _bound_args as canonical_args
from worker_notice import Expected, encode as encode_notice

SQL = """
WITH pinned AS (
  SELECT %s::uuid AS account_id, %s::uuid AS organization_id,
         %s::uuid AS local_incarnation, %s::bigint AS account_generation,
         %s::bigint AS member_generation,
         %s::uuid AS family_id,%s::uuid AS family_generation,
         %s::uuid AS browser_context,%s::uuid AS pilot_id,%s::uuid AS pilot_incarnation,
         %s::uuid AS worker_id,%s::uuid AS worker_incarnation,%s::uuid AS listener_identity,
         %s::uuid AS attempt_id,%s::text AS source_commit,%s::text AS source_tree,
         %s::text AS profile_id,%s::text AS manifest_hex
)
SELECT CASE
  WHEN c.enabled IS NOT TRUE OR c.local_authority_enabled IS NOT TRUE
    OR c.local_incarnation <> p.local_incarnation THEN 'denied'
  WHEN EXISTS (
    SELECT 1
    FROM public.api_auth_users AS u
    JOIN public.api_identity_memberships AS m
      ON m.user_id=u.id AND m.organization_id=p.organization_id
    JOIN public.api_identity_organizations AS o ON o.id=m.organization_id
    JOIN base2_preview_fence_private.fence AS af
      ON af.kind=1 AND af.scope_key=base2_preview_fence_private.scope_key(
           c.key_bytes,1::smallint,u.id,NULL::uuid)
     AND af.generation=p.account_generation
    JOIN base2_preview_fence_private.fence AS mf
      ON mf.kind=2 AND mf.scope_key=base2_preview_fence_private.scope_key(
           c.key_bytes,2::smallint,m.organization_id,m.user_id)
     AND mf.generation=p.member_generation
    JOIN base2_preview_fence_private.local_mfa_family AS f
      ON f.id=p.family_id AND f.generation=p.family_generation
     AND f.browser_context=p.browser_context AND f.local_incarnation=c.local_incarnation
     AND f.account_key=af.scope_key AND f.member_key=mf.scope_key
     AND f.account_generation=af.generation AND f.member_generation=mf.generation
     AND f.retired_at IS NULL AND f.expires_at>pg_catalog.statement_timestamp()
    JOIN base2_preview_fence_private.local_pilot AS q
      ON q.id=p.pilot_id AND q.incarnation=p.pilot_incarnation
     AND q.family_id=f.id AND q.family_generation=f.generation
     AND q.local_incarnation=c.local_incarnation
     AND q.retired_at IS NULL AND q.expires_at>pg_catalog.statement_timestamp()
    JOIN base2_preview_fence_private.local_worker AS w
      ON w.id=p.worker_id AND w.incarnation=p.worker_incarnation
     AND w.pilot_id=q.id AND w.pilot_incarnation=q.incarnation
     AND w.local_incarnation=c.local_incarnation AND w.listener_identity=p.listener_identity
     AND w.attempt_id=p.attempt_id AND w.source_tree=p.source_tree
     AND w.manifest_digest=pg_catalog.decode(p.manifest_hex,'hex')
     AND w.retired_at IS NULL AND w.expires_at>pg_catalog.statement_timestamp()
    JOIN public.sitecontent_sitewizardattempt AS j
      ON j.id=w.attempt_id AND j.site_id=o.tenant_id AND j.actor_id=u.id
     AND j.source_commit=p.source_commit AND j.profile_id=p.profile_id
     AND j.revision=3 AND j.status='generated' AND j.expires_at>pg_catalog.statement_timestamp()
    WHERE u.id=p.account_id
      AND u.is_active IS TRUE AND u.is_email_verified IS TRUE
      AND (u.locked_until IS NULL OR u.locked_until <= pg_catalog.statement_timestamp())
      AND m.role='owner' AND m.status='active'
  ) THEN 'scope_component_current'
  ELSE 'denied'
END
FROM base2_preview_fence_private.control AS c
CROSS JOIN pinned AS p
WHERE c.singleton IS TRUE
"""
TIMEOUTS = "SET LOCAL statement_timeout = '600ms'; SET LOCAL lock_timeout = '300ms'"
PSYCOPG2_IDLE = 0


@dataclass(frozen=True, slots=True, repr=False)
class SyntheticScope:
    canonical: ScopedPins
    family: UUID
    family_generation: UUID
    browser_context: UUID
    pilot: UUID
    pilot_incarnation: UUID
    worker: UUID
    worker_incarnation: UUID
    # Required independent listener binding, not derived from inert IPC.
    listener_identity: UUID
    # Expected tuple from independently checked artifact and private IPC;
    # validate its fields, never treat possession or receipt as authority.
    worker_notice: Expected


@dataclass(frozen=True, slots=True)
class Component:
    result: Literal['disabled','denied','unavailable','scope_component_current']
    browser_authority: Literal['not_issued'] = 'not_issued'


def _bound_args(p: SyntheticScope):
    if type(p) is not SyntheticScope:
        raise ValueError()
    basic=canonical_args(p.canonical)
    ids=(p.family,p.family_generation,p.browser_context,p.pilot,p.pilot_incarnation,
         p.worker,p.worker_incarnation,p.listener_identity)
    if any(type(x) is not UUID or not x.int for x in ids):
        raise ValueError()
    n=p.worker_notice
    encode_notice(n)
    return basic+tuple(str(x) for x in ids)+(str(n.attempt),n.commit,n.tree,n.profile,n.manifest_sha256)


def query_once(*, pins: SyntheticScope, open_private_connection,
               private_opt_in: bool = False) -> Component:
    """Fresh single-statement snapshot through separately confined psycopg2.

    The caller owns endpoint and credentials; nothing in this function issues
    or grants them. A cursor, connection, or previous observation is never
    cached, exported or reused. This is not the browser authorization gate.
    """
    if private_opt_in is not True:
        return Component('disabled')
    try:
        args=_bound_args(pins)
    except (TypeError,ValueError,AttributeError):
        return Component('denied')
    conn=None
    cur=None
    transaction_owned=False
    result=Component('unavailable')
    cleanup=True
    try:
        conn=open_private_connection()
        # Only an exclusively owned, idle, freshly returned native connection.
        # An already active snapshot is not discarded and then reused as trust.
        if conn.closed or conn.get_transaction_status()!=PSYCOPG2_IDLE:
            return result
        conn.set_session(isolation_level='READ COMMITTED',readonly=True,
                         deferrable=False,autocommit=False)
        transaction_owned=True
        cur=conn.cursor()
        cur.execute(TIMEOUTS)
        cur.execute(SQL,args)
        rows=cur.fetchmany(2)
        if type(rows) is list and len(rows)==1 and type(rows[0]) is tuple and len(rows[0])==1:
            field=rows[0][0]
            if type(field) is str and field in ('denied','scope_component_current'):
                result=Component(field)
    except Exception:
        result=Component('unavailable')
    finally:
        if cur is not None:
            try:
                cur.close()
            except Exception:
                cleanup=False
        if conn is not None:
            if transaction_owned:
                try:
                    conn.rollback()
                except Exception:
                    cleanup=False
            try:
                conn.close()
            except Exception:
                cleanup=False
    return result if cleanup else Component('unavailable')
