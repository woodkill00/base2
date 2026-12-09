"""Isolated M6 draft: store one bounded, PII-free catalog receipt per site."""

import importlib
import os

from django.core.validators import RegexValidator
from django.db import migrations, models

TABLE = "public.sitecontent_ownersitehealthobservation"
SITE = "site_id=current_setting('app.tenant_id',true)"
FRESH = "observed_at BETWEEN statement_timestamp()-interval '30 days' AND statement_timestamp()"


def configure(apps, editor):
    if editor.connection.vendor != "postgresql":
        return
    roles = importlib.import_module("sitecontent.migrations.0034_public_content_runtime_scope")
    runtime = roles.role_name(editor)
    editor.execute(f"REVOKE ALL ON {TABLE} FROM PUBLIC")
    editor.execute(f"ALTER TABLE {TABLE} ENABLE ROW LEVEL SECURITY")
    editor.execute(f"ALTER TABLE {TABLE} FORCE ROW LEVEL SECURITY")
    editor.execute(
        f"CREATE POLICY owner_health_read ON {TABLE} FOR SELECT TO {runtime} "
        f"USING ({SITE} AND {FRESH})"
    )
    editor.execute(f"GRANT SELECT ON {TABLE} TO {runtime}")
    # Enforce only a bounded array of canonical paths at the storage boundary too.
    editor.execute(
        r"""
        CREATE FUNCTION public.base2_owner_health_routes_valid(payload jsonb)
        RETURNS boolean LANGUAGE plpgsql IMMUTABLE STRICT SET search_path=pg_catalog AS $$
        BEGIN
          IF jsonb_typeof(payload) <> 'array' THEN RETURN false; END IF;
          IF jsonb_array_length(payload) > 200 THEN RETURN false; END IF;
          RETURN NOT EXISTS (
            SELECT 1 FROM jsonb_array_elements(payload) AS route(item)
            WHERE jsonb_typeof(item) <> 'string'
               OR length(item #>> '{}') > 160
               OR (item #>> '{}') COLLATE "C" !~ '^/([a-z0-9_-]+(/[a-z0-9_-]+)*)?$'
          );
        END
        $$;
        """,
        params=None,
    )
    editor.execute(
        f"ALTER TABLE {TABLE} ADD CONSTRAINT owner_health_receipt_redacted CHECK ("
        "site_id COLLATE \"C\" ~ '^[a-z][a-z0-9-]{2,62}$' AND "
        "public.base2_owner_health_routes_valid(affected_routes) AND ("
        "(status IN ('unknown','healthy') AND failure_count=0 AND affected_routes='[]'::jsonb) OR "
        "(status='failed' AND failure_count>0 AND affected_routes<>'[]'::jsonb) OR "
        "(status='partial' AND (affected_routes='[]'::jsonb OR failure_count>0))))"
    )
    writer_name = os.environ.get("BASE2_LOCAL_HEALTH_WRITER_ROLE", "").strip()
    if not writer_name:
        return
    writer = roles.role_name(editor, "BASE2_LOCAL_HEALTH_WRITER_ROLE")
    if os.environ.get("ENV", "development").strip().lower() not in {"development", "test"}:
        raise RuntimeError("owner_health:writer_is_local_only")
    worker_roles = {
        os.environ.get(name, "").strip()
        for name in (
            "API_RUNTIME_DB_USER",
            "WORKSPACE_DB_USER",
            "WORKSPACE_WORKER_DB_USER",
            "RUNTIME_WORKER_DB_USER",
            "EMAIL_WORKER_DB_USER",
            "DATA_RIGHTS_WORKER_DB_USER",
        )
    }
    if writer == runtime or writer_name in worker_roles:
        raise RuntimeError("owner_health:separate_local_role_required")
    editor.execute(
        f"CREATE POLICY owner_health_writer_read ON {TABLE} FOR SELECT TO {writer} USING ({SITE})"
    )
    editor.execute(
        f"CREATE POLICY owner_health_writer_insert ON {TABLE} FOR INSERT TO {writer} "
        f"WITH CHECK ({SITE} AND {FRESH})"
    )
    editor.execute(
        f"CREATE POLICY owner_health_writer_update ON {TABLE} FOR UPDATE TO {writer} "
        f"USING ({SITE}) WITH CHECK ({SITE} AND {FRESH})"
    )
    editor.execute(
        f"CREATE POLICY owner_health_writer_prune ON {TABLE} FOR DELETE TO {writer} "
        f"USING ({SITE} AND observed_at<statement_timestamp()-interval '30 days')"
    )
    editor.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {TABLE} TO {writer}")


def reverse(apps, editor):
    if editor.connection.vendor != "postgresql":
        return
    editor.execute(f"ALTER TABLE {TABLE} DROP CONSTRAINT owner_health_receipt_redacted")
    editor.execute("DROP FUNCTION public.base2_owner_health_routes_valid(jsonb)")


class Migration(migrations.Migration):
    dependencies = [("sitecontent", "0039_feature126_composer")]
    operations = [
        migrations.CreateModel(
            name="OwnerSiteHealthObservation",
            fields=[
                (
                    "site_id",
                    models.CharField(
                        max_length=63,
                        primary_key=True,
                        serialize=False,
                        validators=[
                            RegexValidator(
                                r"^[a-z][a-z0-9-]{2,62}$", "Enter a canonical site identifier."
                            )
                        ],
                    ),
                ),
                ("observed_at", models.DateTimeField()),
                (
                    "status",
                    models.CharField(
                        max_length=8,
                        choices=[
                            (s, s.title()) for s in ("unknown", "healthy", "failed", "partial")
                        ],
                    ),
                ),
                ("failure_count", models.PositiveIntegerField()),
                ("affected_routes", models.JSONField(default=list)),
            ],
            options={
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(status__in=("unknown", "healthy", "failed", "partial"))
                        & models.Q(failure_count__lte=10_000),
                        name="owner_health_receipt_bounds",
                    )
                ]
            },
        ),
        migrations.RunPython(configure, reverse),
    ]
