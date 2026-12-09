"""Additional, read-only authority capability for the dedicated local worker."""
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
    editor.execute(SQL, params=None)
    editor.execute(f"REVOKE ALL ON FUNCTION {SIGNATURE} FROM PUBLIC")
    if role is not None:
        editor.execute(f"GRANT EXECUTE ON FUNCTION {SIGNATURE} TO {role}")


def uninstall(apps, editor):
    if editor.connection.vendor == "postgresql":
        editor.execute(f"DROP FUNCTION {SIGNATURE}")
