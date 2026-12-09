"""Private workflow state. Import through sitecontent.models at integration."""

from django.db import models


class LeadInboxState(models.Model):
    class Status(models.TextChoices):
        NEW = "new", "New"
        IN_PROGRESS = "in_progress", "In progress"
        HANDLED = "handled", "Handled"

    submission = models.OneToOneField(
        "sitecontent.FormSubmission",
        primary_key=True,
        on_delete=models.CASCADE,
        related_name="lead_inbox_state",
    )
    assignee_id = models.UUIDField(null=True, blank=True, db_index=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.NEW)
    revision = models.PositiveIntegerField(default=1)

    class Meta:
        app_label = "sitecontent"
        constraints = [
            models.CheckConstraint(
                condition=models.Q(status__in=("new", "in_progress", "handled")),
                name="lead_inbox_state_valid_status",
            ),
            models.CheckConstraint(
                condition=models.Q(revision__gte=1), name="lead_inbox_state_revision"
            ),
        ]


class LeadInboxNote(models.Model):
    state = models.ForeignKey(LeadInboxState, on_delete=models.CASCADE, related_name="notes")
    author_id = models.UUIDField()
    body = models.CharField(max_length=2000)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = "sitecontent"
        ordering = ("created_at", "id")


class LeadInboxPrivacyTombstone(models.Model):
    """Internal parent-only marker; no intake fields, timestamp or actor data."""

    submission = models.OneToOneField(
        "sitecontent.FormSubmission",
        primary_key=True,
        on_delete=models.CASCADE,
        related_name="+",
        # PostgreSQL uses an explicit ON DELETE CASCADE for canonical SQL
        # deletion too; Django's normal cascade applies on other backends.
        db_constraint=False,
    )

    class Meta:
        app_label = "sitecontent"
        default_permissions = ()
