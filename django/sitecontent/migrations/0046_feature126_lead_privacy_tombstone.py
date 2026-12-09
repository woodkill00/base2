"""Prevent a legacy empty-payload scrub from recreating retained lead state."""

from importlib import import_module

from django.db import migrations, models
from django.db.models.deletion import CASCADE

from sitecontent.feature126.lead_privacy import table_sql, upgraded_definitions


def install(_apps, editor):
    if editor.connection.vendor != "postgresql":
        return
    # Validate the historical SQL and all replacement anchors before changing DDL.
    functions = upgraded_definitions()
    roles = import_module("sitecontent.migrations.0034_public_content_runtime_scope")
    workspace = roles.role_name(editor, "WORKSPACE_DB_USER")
    api = roles.role_name(editor, "API_RUNTIME_DB_USER")
    editor.execute(table_sql(workspace, api), params=None)
    for statement in functions:
        editor.execute(statement, params=None)


class Migration(migrations.Migration):
    dependencies = [("sitecontent", "0045_merge_workspace_and_owner_lifecycle")]
    # Rolling back would erase private retirement markers and re-expose
    # previously scrubbed parent rows. Restore from an approved forward repair.
    operations = [
        migrations.CreateModel(
            name="LeadInboxPrivacyTombstone",
            fields=[
                (
                    "submission",
                    models.OneToOneField(
                        db_constraint=False, on_delete=CASCADE, primary_key=True,
                        related_name="+", serialize=False, to="sitecontent.formsubmission",
                    ),
                ),
            ],
            options={"default_permissions": ()},
        ),
        migrations.RunPython(install),
    ]
