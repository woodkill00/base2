"""Private lead workflow, attached to the canonical form submission."""

import importlib
from pathlib import Path

import django.db.models.deletion
from django.db import migrations, models

SIGNATURES = (
    "public.base2_lead_inbox_assignees(uuid,text)",
    "public.base2_lead_inbox_find(uuid,uuid,text,text,uuid,integer,timestamptz,uuid)",
    "public.base2_lead_inbox_patch(uuid,uuid,integer,text,text,uuid,text)",
)
PRIVATE_SIGNATURES = (
    "public.base2_lead_inbox_member(text,uuid)",
    "public.base2_lead_inbox_clear_notes()",
    "public.base2_lead_inbox_unassign()",
    "public.base2_lead_inbox_unassign_inactive()",
)


def configure(_apps, editor):
    if editor.connection.vendor != "postgresql":
        return
    role_helper = importlib.import_module(
        "sitecontent.migrations.0034_public_content_runtime_scope"
    )
    role = role_helper.role_name(editor, "WORKSPACE_DB_USER")
    for table in ("sitecontent_leadinboxstate", "sitecontent_leadinboxnote"):
        editor.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
        editor.execute(f"REVOKE ALL ON TABLE public.{table} FROM PUBLIC, {role}")
    editor.execute(
        Path(__file__).with_name("lead_inbox.sql").read_text(encoding="utf-8"), params=None
    )
    for signature in PRIVATE_SIGNATURES + SIGNATURES:
        editor.execute(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC")
    for signature in SIGNATURES:
        editor.execute(f"GRANT EXECUTE ON FUNCTION {signature} TO {role}")


def reverse(_apps, editor):
    if editor.connection.vendor != "postgresql":
        return
    editor.execute("DROP TRIGGER lead_inbox_clear_notes ON public.sitecontent_formsubmission")
    editor.execute("DROP TRIGGER lead_inbox_unassign ON public.api_identity_memberships")
    editor.execute("DROP TRIGGER lead_inbox_unassign_inactive ON public.api_auth_users")
    for signature in SIGNATURES + PRIVATE_SIGNATURES:
        editor.execute(f"DROP FUNCTION {signature}")


class Migration(migrations.Migration):
    # Root integration should extend this dependency to the latest lifecycle migration.
    dependencies = [("sitecontent", "0037_feature126_release")]
    operations = [
        migrations.CreateModel(
            name="LeadInboxState",
            fields=[
                (
                    "submission",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE,
                        primary_key=True,
                        related_name="lead_inbox_state",
                        serialize=False,
                        to="sitecontent.formsubmission",
                    ),
                ),
                ("assignee_id", models.UUIDField(blank=True, db_index=True, null=True)),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("new", "New"),
                            ("in_progress", "In progress"),
                            ("handled", "Handled"),
                        ],
                        default="new",
                        max_length=16,
                    ),
                ),
                ("revision", models.PositiveIntegerField(default=1)),
            ],
            options={
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(status__in=("new", "in_progress", "handled")),
                        name="lead_inbox_state_valid_status",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(revision__gte=1), name="lead_inbox_state_revision"
                    ),
                ]
            },
        ),
        migrations.CreateModel(
            name="LeadInboxNote",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("author_id", models.UUIDField()),
                ("body", models.CharField(max_length=2000)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "state",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="notes",
                        to="sitecontent.leadinboxstate",
                    ),
                ),
            ],
            options={"ordering": ("created_at", "id")},
        ),
        migrations.RunPython(configure, reverse),
    ]
