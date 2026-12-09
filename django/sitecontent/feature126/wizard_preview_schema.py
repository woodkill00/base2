"""Additional, read-only authority capability for the dedicated local worker."""
import os

from sitecontent.feature126.wizard_worker_schema import MEMBER, TABLE, worker_role

SIGNATURE = "public.base2_wizard_preview_allowed(text,text,uuid,integer,text)"
SQL = f"""
CREATE FUNCTION public.base2_wizard_preview_allowed(
    p_site text, p_source text, p_attempt uuid, p_revision integer, p_profile text
)
RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE
  job {TABLE}%ROWTYPE;
BEGIN
  IF p_revision IS NULL OR p_revision <> 3 THEN RETURN false; END IF;
  SELECT * INTO job FROM {TABLE}
    WHERE id=p_attempt AND site_id=p_site AND source_commit=p_source
      AND status='generated' AND revision=p_revision AND profile_id=p_profile
      AND expires_at>clock_timestamp()
    FOR SHARE;
  IF NOT FOUND THEN RETURN false; END IF;
  PERFORM member.user_id FROM ({MEMBER}) member;
  RETURN FOUND AND job.expires_at>clock_timestamp();
END $$;
"""


def install(apps, editor):
    if editor.connection.vendor != "postgresql":
        return
    role = worker_role(editor)
    if role is not None:
        # Do not add this capability to a privileged local login, even if it
        # satisfies the historical worker's separate-role check.
        with editor.connection.cursor() as cursor:
            cursor.execute(
                """SELECT NOT (rolsuper OR rolcreatedb OR rolcreaterole OR rolbypassrls)
                          AND NOT has_schema_privilege(rolname, 'public', 'CREATE')
                          AND NOT has_table_privilege(rolname, %s, %s)
                          AND NOT has_any_column_privilege(rolname, %s, %s)
                   FROM pg_roles WHERE rolname=%s""",
                (TABLE, "SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER",
                 TABLE, "SELECT,INSERT,UPDATE,REFERENCES",
                 os.environ["SITE_WIZARD_WORKER_DB_USER"].strip()),
            )
            if cursor.fetchone() != (True,):
                raise RuntimeError("wizard_preview_worker_role_not_restricted")
    editor.execute(SQL, params=None)
    editor.execute(f"REVOKE ALL ON FUNCTION {SIGNATURE} FROM PUBLIC")
    if role is not None:
        editor.execute(f"GRANT EXECUTE ON FUNCTION {SIGNATURE} TO {role}")


def uninstall(apps, editor):
    if editor.connection.vendor == "postgresql":
        editor.execute(f"DROP FUNCTION {SIGNATURE}")
