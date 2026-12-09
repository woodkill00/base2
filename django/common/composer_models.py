"""Canonical Django state for page composer drafts (never public releases)."""
import uuid

from django.db import models


class PageComposerRevision(models.Model):
    # Registered by sitecontent, the app that owns the existing page and migrations.
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    site_id = models.CharField(max_length=63)
    page = models.ForeignKey('sitecontent.ContentRecord', on_delete=models.CASCADE)
    revision = models.PositiveIntegerField()
    layout = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = 'sitecontent'
        constraints = [
            models.UniqueConstraint(
                fields=['site_id', 'page', 'revision'], name='composer_page_revision_uq'
            ),
            models.CheckConstraint(
                condition=models.Q(revision__gte=1), name='composer_revision_positive'
            ),
        ]
