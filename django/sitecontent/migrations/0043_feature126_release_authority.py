"""Read current release actor role on the same PostgreSQL transaction as activation."""
from importlib import import_module

from django.db import migrations

SIGNATURE = "public.base2_release_member_role(uuid)"
SQL = """
CREATE FUNCTION public.base2_release_member_role(p_actor uuid)
RETURNS text
LANGUAGE SQL SECURITY DEFINER SET search_path=pg_catalog AS $$
  SELECT m.role
  FROM public.api_identity_memberships m
  JOIN public.api_identity_organizations o ON o.id=m.organization_id
  JOIN public.api_auth_users u ON u.id=m.user_id AND u.is_active
  WHERE p_actor IS NOT NULL AND m.user_id=p_actor AND m.status='active'
    AND o.tenant_id=current_setting('app.tenant_id',true)
  FOR SHARE OF m,u;
$$;
"""


def configure(apps, editor):
    if editor.connection.vendor != "postgresql":
        return
    helper = import_module("sitecontent.migrations.0034_public_content_runtime_scope")
    workspace = helper.role_name(editor, "WORKSPACE_DB_USER")
    editor.execute(SQL, params=None)
    editor.execute(f"REVOKE ALL ON FUNCTION {SIGNATURE} FROM PUBLIC")
    editor.execute(f"GRANT EXECUTE ON FUNCTION {SIGNATURE} TO {workspace}")


def reverse(apps, editor):
    if editor.connection.vendor == "postgresql":
        editor.execute(f"DROP FUNCTION {SIGNATURE}")


class Migration(migrations.Migration):
    dependencies = [("sitecontent", "0042_site_seo_draft")]
    operations = [migrations.RunPython(configure, reverse)]
