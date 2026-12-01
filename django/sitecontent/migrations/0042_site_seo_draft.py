"""Default-off isolated SEO drafts; public release rows are untouched."""

import importlib
import uuid

from django.db import migrations, models
from django.core.validators import RegexValidator


TABLE = "public.sitecontent_siteseodraft"


def configure(apps, editor):
    if editor.connection.vendor != "postgresql":
        return
    role = importlib.import_module("sitecontent.migrations.0034_public_content_runtime_scope").role_name(editor)
    editor.execute(f"REVOKE ALL ON {TABLE} FROM PUBLIC")
    editor.execute(f"ALTER TABLE {TABLE} ENABLE ROW LEVEL SECURITY")
    guard = "enabled AND site_id=current_setting('app.tenant_id',true)"
    editor.execute(f"CREATE POLICY site_seo_draft_read ON {TABLE} FOR SELECT TO {role} USING ({guard})")
    editor.execute(
        f"CREATE POLICY site_seo_draft_edit ON {TABLE} FOR UPDATE TO {role} "
        f"USING ({guard}) WITH CHECK ({guard})"
    )
    editor.execute(f"GRANT SELECT ON {TABLE} TO {role}")
    editor.execute(f"GRANT UPDATE (metadata, redirects, version, updated_at) ON {TABLE} TO {role}")


def reverse(apps, editor):
    if editor.connection.vendor != "postgresql":
        return
    role = importlib.import_module("sitecontent.migrations.0034_public_content_runtime_scope").role_name(editor)
    editor.execute(f"REVOKE UPDATE (metadata, redirects, version, updated_at) ON {TABLE} FROM {role}")
    editor.execute(f"REVOKE SELECT ON {TABLE} FROM {role}")
    editor.execute(f"DROP POLICY site_seo_draft_read ON {TABLE}")
    editor.execute(f"DROP POLICY site_seo_draft_edit ON {TABLE}")


class Migration(migrations.Migration):
    dependencies = [("sitecontent", "0041_feature126_wizard_worker")]
    operations = [
        migrations.CreateModel(
            name="SiteSeoDraft",
            fields=[
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "site_id",
                    models.CharField(
                        max_length=63,
                        primary_key=True,
                        serialize=False,
                        validators=[RegexValidator(r"^[a-z][a-z0-9-]{2,62}$", "Enter a canonical site identifier.")],
                    ),
                ),
                ("enabled", models.BooleanField(default=False)),
                ("version", models.UUIDField(default=uuid.uuid4, editable=False)),
                ("route_catalog", models.JSONField(default=list)),
                ("approved_share_image_paths", models.JSONField(default=list)),
                ("reserved_paths", models.JSONField(default=list)),
                ("metadata", models.JSONField(default=dict)),
                ("redirects", models.JSONField(default=dict)),
            ],
            options={"abstract": False},
        ),
        migrations.RunPython(configure, reverse),
    ]
