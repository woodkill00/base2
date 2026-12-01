"""Provide append-only composer revisions to the tenant-bound workspace role."""
import uuid
from importlib import import_module

from django.db import migrations, models
from django.db.models.deletion import CASCADE


TABLE = 'sitecontent_pagecomposerrevision'
SITE = """site_id=current_setting('app.tenant_id',true)
          AND EXISTS (
              SELECT 1 FROM public.sitecontent_contentrecord c
              WHERE c.id=page_id AND c.site_id=sitecontent_pagecomposerrevision.site_id
                AND c.deleted_at IS NULL
          )"""


def configure(apps, editor):
    if editor.connection.vendor != 'postgresql':
        return
    existing_security = import_module('sitecontent.migrations.0034_public_content_runtime_scope')
    role = existing_security.role_name(editor, 'WORKSPACE_DB_USER')
    with editor.connection.cursor() as cursor:
        cursor.execute(f'ALTER TABLE {TABLE} ENABLE ROW LEVEL SECURITY')
        cursor.execute(f'ALTER TABLE {TABLE} FORCE ROW LEVEL SECURITY')
        cursor.execute(f'GRANT SELECT, INSERT ON TABLE {TABLE} TO {role}')
        cursor.execute(f'CREATE POLICY composer_draft_read ON {TABLE} FOR SELECT TO {role} USING ({SITE})')
        cursor.execute(
            f'CREATE POLICY composer_draft_append ON {TABLE} FOR INSERT TO {role} '
            f"WITH CHECK ({SITE} AND jsonb_typeof(layout)='object' "
            f"AND layout->'schemaVersion'='1'::jsonb AND jsonb_typeof(layout->'blocks')='array' "
            f"AND jsonb_array_length(layout->'blocks')<=16 AND octet_length(layout::text)<=32768)"
        )


def revert(apps, editor):
    if editor.connection.vendor != 'postgresql':
        return
    existing_security = import_module('sitecontent.migrations.0034_public_content_runtime_scope')
    role = existing_security.role_name(editor, 'WORKSPACE_DB_USER')
    with editor.connection.cursor() as cursor:
        cursor.execute(f'DROP POLICY composer_draft_append ON {TABLE}')
        cursor.execute(f'DROP POLICY composer_draft_read ON {TABLE}')
        cursor.execute(f'REVOKE SELECT, INSERT ON TABLE {TABLE} FROM {role}')


class Migration(migrations.Migration):
    dependencies = [('sitecontent', '0038_lead_inbox')]
    operations = [
        migrations.CreateModel(
            name='PageComposerRevision',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('site_id', models.CharField(max_length=63)),
                ('page', models.ForeignKey(on_delete=CASCADE, to='sitecontent.contentrecord')),
                ('revision', models.PositiveIntegerField()),
                ('layout', models.JSONField()),
                ('created_at', models.DateTimeField(auto_now_add=True)),
            ],
            options={'constraints': [
                models.UniqueConstraint(fields=['site_id', 'page', 'revision'], name='composer_page_revision_uq'),
                models.CheckConstraint(condition=models.Q(revision__gte=1), name='composer_revision_positive'),
            ]},
        ),
        migrations.RunPython(configure, revert),
    ]
