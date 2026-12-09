"""Optional pilot host capabilities. No existing API/worker role inherits them."""
from __future__ import annotations

import os
from importlib import import_module

TABLE = "public.sitecontent_sitewizardattempt"
CLAIM = "public.base2_wizard_claim(text,text,uuid)"
FINISH = "public.base2_wizard_finish(text,uuid,integer,text)"
FUNCTIONS = (CLAIM, FINISH)
POLICY = "site_wizard_schema_worker"

MEMBER = """
  SELECT m.user_id FROM public.api_identity_memberships m
  JOIN public.api_identity_organizations o ON o.id=m.organization_id
  JOIN public.api_auth_users u ON u.id=m.user_id AND u.is_active
  WHERE o.tenant_id=job.site_id AND m.user_id=job.actor_id
    AND m.status='active' AND m.role IN ('owner','admin')
  FOR SHARE OF m, u
"""

SQL = rf"""
CREATE FUNCTION public.base2_wizard_claim(p_site text, p_source text, p_attempt uuid)
RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE
  job {TABLE}%ROWTYPE;
BEGIN
  IF p_site IS NULL OR p_site !~ '^[a-z][a-z0-9-]{{2,62}}$'
     OR p_source IS NULL OR p_source !~ '^[a-f0-9]{{40}}$' OR p_attempt IS NULL THEN
    RETURN NULL;
  END IF;
  SELECT * INTO job FROM {TABLE}
    WHERE id=p_attempt AND site_id=p_site AND source_commit=p_source
      AND status='queued' AND expires_at>statement_timestamp() FOR UPDATE;
  IF NOT FOUND THEN RETURN NULL; END IF;
  PERFORM member.user_id FROM ({MEMBER}) member;
  IF NOT FOUND THEN RETURN NULL; END IF;
  UPDATE {TABLE} SET status='generating', revision=revision+1, updated_at=statement_timestamp()
    WHERE id=job.id;
  RETURN jsonb_build_object('attempt_id',job.id, 'source_commit',job.source_commit,
    'runner_input',job.runner_input, 'revision',job.revision+1);
END $$;

CREATE FUNCTION public.base2_wizard_finish(
    p_site text, p_attempt uuid, p_revision integer, p_status text
)
RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE
  job {TABLE}%ROWTYPE;
BEGIN
  IF p_site IS NULL OR p_site !~ '^[a-z][a-z0-9-]{{2,62}}$' OR p_attempt IS NULL
     OR p_revision IS NULL OR p_revision <> 2 OR p_status IS NULL
     OR p_status NOT IN ('generated', 'failed') THEN RETURN false; END IF;
  SELECT * INTO job FROM {TABLE}
    WHERE id=p_attempt AND site_id=p_site AND status='generating' AND revision=p_revision
    FOR UPDATE;
  IF NOT FOUND THEN RETURN false; END IF;
  PERFORM member.user_id FROM ({MEMBER}) member;
  IF NOT FOUND OR job.expires_at<=statement_timestamp() THEN
    UPDATE {TABLE} SET status='expired', revision=revision+1, updated_at=statement_timestamp()
      WHERE id=job.id;
    RETURN false;
  END IF;
  UPDATE {TABLE} SET status=p_status, revision=revision+1, updated_at=statement_timestamp()
    WHERE id=job.id;
  RETURN true;
END $$;
"""


def worker_role(editor):
    name = os.environ.get("SITE_WIZARD_WORKER_DB_USER", "").strip()
    if not name:
        return None
    if os.environ.get("ENV", "development").strip().lower() not in {"development", "test"}:
        raise RuntimeError("wizard_worker_is_local_only")
    denied = [os.environ.get(key, "").strip() for key in (
        "WORKSPACE_DB_USER", "WORKSPACE_WORKER_DB_USER", "API_RUNTIME_DB_USER",
        "RUNTIME_WORKER_DB_USER", "DATA_RIGHTS_WORKER_DB_USER", "EMAIL_WORKER_DB_USER",
        "DB_USER",
    )]
    if name in denied:
        raise RuntimeError("wizard_worker_role_not_dedicated")
    role = import_module("sitecontent.migrations.0034_public_content_runtime_scope")
    quoted = role.role_name(editor, "SITE_WIZARD_WORKER_DB_USER")
    with editor.connection.cursor() as cursor:
        cursor.execute(
            """SELECT rolcanlogin AND NOT rolinherit AND NOT rolreplication
                      AND NOT EXISTS (SELECT 1 FROM pg_auth_members WHERE member=pg_roles.oid)
               FROM pg_roles WHERE rolname=%s""",
            (name,),
        )
        row = cursor.fetchone()
    if row is None or not row[0]:
        raise RuntimeError("wizard_worker_role_not_dedicated")
    return quoted


def install(apps, editor):
    if editor.connection.vendor != "postgresql":
        return
    role = worker_role(editor)
    # Determine the exact owner for the narrow definer policy, even on FORCE RLS.
    with editor.connection.cursor() as cursor:
        cursor.execute("SELECT CURRENT_USER")
        owner_name = cursor.fetchone()[0]
    owner = editor.connection.ops.quote_name(owner_name)
    editor.execute(
        f"CREATE POLICY {POLICY} ON {TABLE} FOR ALL TO {owner} "
        "USING (true) WITH CHECK (true)"
    )
    editor.execute(SQL, params=None)
    for sig in FUNCTIONS:
        editor.execute(f"REVOKE ALL ON FUNCTION {sig} FROM PUBLIC")
        if role is not None:
            editor.execute(f"GRANT EXECUTE ON FUNCTION {sig} TO {role}")


def uninstall(apps, editor):
    if editor.connection.vendor != "postgresql":
        return
    for sig in reversed(FUNCTIONS):
        editor.execute(f"DROP FUNCTION {sig}")
    editor.execute(f"DROP POLICY {POLICY} ON {TABLE}")
