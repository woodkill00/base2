"""Concrete provisioning intent; keep existing site records independent."""
from django.db import models

from common.models import SiteWizardAttemptRecord


class SiteWizardAttempt(SiteWizardAttemptRecord):
    site_id = models.CharField(max_length=63)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("site_id", "actor_id", "request_id"),
                                    name="site_wizard_request_scope_uq"),
            models.CheckConstraint(condition=models.Q(revision__gte=1),
                                   name="site_wizard_revision_positive_ck"),
            models.CheckConstraint(
                condition=models.Q(status__in=SiteWizardAttemptRecord.State.values),
                name="site_wizard_status_ck",
            ),
            models.CheckConstraint(condition=models.Q(expires_at__gt=models.F("created_at")),
                                   name="site_wizard_expiry_order_ck"),
        ]
        indexes = [models.Index(fields=("site_id", "actor_id", "status", "expires_at"),
                                name="site_wizard_actor_queue_idx")]
