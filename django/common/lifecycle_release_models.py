"""Canonical Django read models for the SQL-managed Feature 126 release rows.

Import these models from sitecontent.models when numbering the release migration.
Lifecycle writes belong to the transactional repository, not Django admin forms.
"""

from django.db import models


class LifecycleReleaseRow(models.Model):
    site_id = models.CharField(max_length=63)

    class Meta:
        abstract = True
        app_label = "sitecontent"
        managed = False


class LifecycleSiteRelease(LifecycleReleaseRow):
    release_id = models.UUIDField(primary_key=True)
    base_generation = models.PositiveBigIntegerField()
    digest = models.CharField(max_length=64)
    manifest = models.JSONField()
    created_by = models.UUIDField()
    created_at = models.DateTimeField()

    class Meta(LifecycleReleaseRow.Meta):
        db_table = "sitecontent_lcrelease"


class LifecycleReleasePointer(LifecycleReleaseRow):
    site_id = models.CharField(max_length=63, primary_key=True)
    generation = models.PositiveBigIntegerField()
    release_id = models.UUIDField(null=True)
    enabled = models.BooleanField()

    class Meta(LifecycleReleaseRow.Meta):
        db_table = "sitecontent_lcreleasepointer"


class LifecycleReleaseEvidence(LifecycleReleaseRow):
    evidence_id = models.UUIDField(primary_key=True)
    release_id = models.UUIDField()
    artifact_digest = models.CharField(max_length=64)
    sequence = models.PositiveBigIntegerField()
    healthy = models.BooleanField()
    observed_at = models.DateTimeField()

    class Meta(LifecycleReleaseRow.Meta):
        db_table = "sitecontent_lcreleaseevidence"


class LifecycleReleaseApproval(LifecycleReleaseRow):
    approval_id = models.UUIDField(primary_key=True)
    release_id = models.UUIDField()
    expected_generation = models.PositiveBigIntegerField()
    evidence_id = models.UUIDField()
    mode = models.CharField(max_length=8)
    approved_by = models.UUIDField()
    issued_at = models.DateTimeField()

    class Meta(LifecycleReleaseRow.Meta):
        db_table = "sitecontent_lcreleaseapproval"


class LifecycleReleaseRevocation(LifecycleReleaseRow):
    approval_id = models.UUIDField(primary_key=True)
    revoked_by = models.UUIDField()
    revoked_at = models.DateTimeField()

    class Meta(LifecycleReleaseRow.Meta):
        db_table = "sitecontent_lcreleaserevocation"


class LifecycleReleaseTransition(LifecycleReleaseRow):
    pk = models.CompositePrimaryKey("site_id", "generation")
    generation = models.PositiveBigIntegerField()
    release_id = models.UUIDField()
    previous_release_id = models.UUIDField(null=True)
    approval_id = models.UUIDField(unique=True)
    mode = models.CharField(max_length=8)
    activated_by = models.UUIDField()
    activated_at = models.DateTimeField()

    class Meta(LifecycleReleaseRow.Meta):
        db_table = "sitecontent_lcreleasetransition"
