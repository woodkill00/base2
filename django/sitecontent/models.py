from __future__ import annotations

import hashlib
import json
import re
import uuid
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.core.exceptions import ValidationError
from django.core.validators import (
    EmailValidator,
    MaxValueValidator,
    MinValueValidator,
    RegexValidator,
    URLValidator,
)
from django.db import models, transaction
from django.utils import timezone

from common.composer_models import PageComposerRevision as PageComposerRevision
from common.lifecycle_release_models import (
    LifecycleReleaseApproval as LifecycleReleaseApproval,
)
from common.lifecycle_release_models import (
    LifecycleReleaseEvidence as LifecycleReleaseEvidence,
)
from common.lifecycle_release_models import (
    LifecycleReleasePointer as LifecycleReleasePointer,
)
from common.lifecycle_release_models import (
    LifecycleReleaseRevocation as LifecycleReleaseRevocation,
)
from common.lifecycle_release_models import (
    LifecycleReleaseTransition as LifecycleReleaseTransition,
)
from common.lifecycle_release_models import (
    LifecycleSiteRelease as LifecycleSiteRelease,
)
from common.models import (
    CONTENT_TYPE_KEY_PATTERN,
    WORKSPACE_SNAPSHOT_CONTEXT,
    content_identifier_validator,
    content_type_key_validator,
    operations_identifier_validator,
    read_workspace_snapshot,
    validate_closed_mapping,
    validate_operations_dimensions,
    validate_public_content,
    workspace_record_snapshot,
)
from common.models import (
    ReviewApproval as CanonicalReviewApproval,
)
from common.models import (
    ReviewDigestBatch as CanonicalReviewDigestBatch,
)
from common.models import (
    ReviewNotificationDelivery as CanonicalReviewNotificationDelivery,
)
from common.models import (
    ReviewNotificationIntent as CanonicalReviewNotificationIntent,
)
from common.models import (
    ReviewSubject as CanonicalReviewSubject,
)
from common.models import (
    WorkspacePolicy as CanonicalWorkspacePolicy,
)
from sitecontent.lead_inbox_models import (
    LeadInboxNote as LeadInboxNote,
)
from sitecontent.lead_inbox_models import (
    LeadInboxPrivacyTombstone as LeadInboxPrivacyTombstone,
)
from sitecontent.lead_inbox_models import (
    LeadInboxState as LeadInboxState,
)
from sitecontent.site_wizard_models import SiteWizardAttempt as SiteWizardAttempt

from .policy_locks import begin_workspace_policy_effect

SITE_ID_PATTERN = r"^[a-z][a-z0-9-]{2,62}$"
SHA256_PATTERN = r"^[a-f0-9]{64}$"
site_id_validator = RegexValidator(SITE_ID_PATTERN, "Enter a canonical site identifier.")
sha256_validator = RegexValidator(SHA256_PATTERN, "Enter a lowercase SHA-256 digest.")
email_validator = EmailValidator()
url_validator = URLValidator(schemes=["http", "https"])

RICH_TEXT_NODE_TYPES = {
    "document",
    "paragraph",
    "heading",
    "text",
    "bullet_list",
    "ordered_list",
    "list_item",
    "blockquote",
    "code_block",
    "hard_break",
    "link",
}
RICH_TEXT_KEYS = {"type", "text", "children", "level", "href"}


def validate_structured_rich_text(value, *, depth: int = 0) -> None:
    """Validate a bounded document tree with no HTML or executable attributes."""
    if depth > 8 or not isinstance(value, dict) or set(value) - RICH_TEXT_KEYS:
        raise ValidationError("rich_text_invalid")
    node_type = value.get("type")
    if node_type not in RICH_TEXT_NODE_TYPES:
        raise ValidationError("rich_text_invalid")
    text = value.get("text")
    if text is not None and (not isinstance(text, str) or len(text) > 20_000):
        raise ValidationError("rich_text_invalid")
    href = value.get("href")
    if href is not None:
        try:
            url_validator(href)
        except ValidationError as exc:
            raise ValidationError("rich_text_invalid") from exc
    children = value.get("children", [])
    if not isinstance(children, list) or len(children) > 256:
        raise ValidationError("rich_text_invalid")
    for child in children:
        validate_structured_rich_text(child, depth=depth + 1)


def validate_local_path(value: str) -> None:
    if (
        not value.startswith("/")
        or value.startswith("//")
        or "\\" in value
        or "?" in value
        or "#" in value
    ):
        raise ValidationError("Path must be a canonical local path without query or fragment.")
    if ".." in value.split("/"):
        raise ValidationError("Path traversal is forbidden.")


class SiteOwnedQuerySet(models.QuerySet):
    def for_tenant(self, tenant_id: str):
        if not re.fullmatch(SITE_ID_PATTERN, str(tenant_id or "")):
            raise ValidationError("tenant_invalid")
        return self.filter(site_id=tenant_id)


class SiteOwnedModel(models.Model):
    site_id = models.CharField(max_length=63, validators=[site_id_validator], db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    objects = SiteOwnedQuerySet.as_manager()

    class Meta:
        abstract = True


class ContentTypeDefinition(SiteOwnedModel):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        MIGRATION_PENDING = "migration_pending", "Migration pending"
        PUBLISHED = "published", "Published"
        RETIRED = "retired", "Retired"
        FAILED = "failed", "Failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    type_key = models.CharField(max_length=63, validators=[content_type_key_validator])
    version = models.PositiveIntegerField(default=1, validators=[MinValueValidator(1)])
    name = models.CharField(max_length=120)
    description = models.TextField(blank=True, default="")
    status = models.CharField(max_length=24, choices=Status.choices, default=Status.DRAFT)
    preset_id = models.CharField(
        max_length=63, blank=True, default="", validators=[content_identifier_validator]
    )
    preset_version = models.PositiveIntegerField(default=1, validators=[MinValueValidator(1)])
    compatibility = models.CharField(max_length=24, blank=True, default="additive")
    migration_digest = models.CharField(max_length=64, blank=True, default="")
    lock_version = models.PositiveIntegerField(default=1, validators=[MinValueValidator(1)])
    created_by = models.CharField(max_length=200, blank=True, default="")
    updated_by = models.CharField(max_length=200, blank=True, default="")
    published_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["site_id", "type_key", "version"], name="sitecontent_type_version_uq"
            ),
        ]
        indexes = [
            models.Index(
                fields=["site_id", "type_key", "status"], name="sitecontent_type_state_idx"
            ),
        ]

    def clean(self) -> None:
        super().clean()
        if self.preset_id == "":
            self.preset_id = "custom"
        if self.migration_digest and not re.fullmatch(SHA256_PATTERN, self.migration_digest):
            raise ValidationError({"migration_digest": "migration_digest_invalid"})
        if self.status == self.Status.PUBLISHED and self.published_at is None:
            self.published_at = timezone.now()

    def save(self, *args, **kwargs):
        if not self._state.adding:
            previous = (
                type(self).objects.filter(pk=self.pk).values_list("status", flat=True).first()
            )
            if previous == self.Status.PUBLISHED:
                raise ValidationError("published_definition_immutable")
        self.full_clean()
        return super().save(*args, **kwargs)

    def preview_compatibility(self, *, previous=None) -> dict:
        previous = previous or (
            type(self)
            .objects.filter(
                site_id=self.site_id,
                type_key=self.type_key,
                status=self.Status.PUBLISHED,
                version__lt=self.version,
            )
            .order_by("-version")
            .first()
        )
        current_fields = {field.field_key: field for field in self.fields.all()}
        previous_fields = (
            {field.field_key: field for field in previous.fields.all()} if previous else {}
        )
        removed = sorted(previous_fields.keys() - current_fields.keys())
        added = sorted(current_fields.keys() - previous_fields.keys())
        changed = sorted(
            key
            for key in current_fields.keys() & previous_fields.keys()
            if (
                current_fields[key].field_kind,
                current_fields[key].required,
                current_fields[key].nullable,
                current_fields[key].validation,
            )
            != (
                previous_fields[key].field_kind,
                previous_fields[key].required,
                previous_fields[key].nullable,
                previous_fields[key].validation,
            )
        )
        backfill = (
            sorted(
                key
                for key in added
                if current_fields[key].required and current_fields[key].default_value is None
            )
            if previous
            else []
        )
        classification = (
            "lossy" if removed or changed else "backfill_required" if backfill else "additive"
        )
        payload = {
            "classification": classification,
            "addedFields": added,
            "removedFields": removed,
            "changedFields": changed,
            "backfillFields": backfill,
        }
        payload["digest"] = _snapshot_digest(payload)
        return payload

    def publish(self, *, expected_lock_version: int, confirm_lossy: bool = False) -> dict:
        with transaction.atomic():
            begin_workspace_policy_effect()
            current = type(self).objects.select_for_update().get(pk=self.pk)
            if current.lock_version != expected_lock_version:
                raise ValidationError("definition_version_conflict")
            preview = current.preview_compatibility()
            if preview["classification"] in {"lossy", "backfill_required"} and not confirm_lossy:
                raise ValidationError("lossy_confirmation_required")
            current.status = self.Status.PUBLISHED
            current.compatibility = preview["classification"]
            current.migration_digest = preview["digest"]
            current.published_at = timezone.now()
            current.lock_version += 1
            current.save()
            self.status = current.status
            self.compatibility = current.compatibility
            self.migration_digest = current.migration_digest
            self.published_at = current.published_at
            self.lock_version = current.lock_version
            return preview


class ContentFieldDefinition(models.Model):
    FIELD_KINDS = (
        "short_text",
        "long_text",
        "rich_text",
        "integer",
        "decimal",
        "boolean",
        "date",
        "datetime",
        "enum",
        "slug",
        "url",
        "email",
        "location",
        "reference",
        "references",
        "image",
        "file",
        "json_object",
    )
    VALIDATION_KEYS = {
        "minLength",
        "maxLength",
        "minimum",
        "maximum",
        "decimalPlaces",
        "choices",
        "maximumItems",
        "maximumDepth",
        "targetType",
        "deletionPolicy",
    }
    PRESENTATION_KEYS = {"renderer", "width", "helpText", "placeholder", "group"}
    RENDERERS = {
        "text",
        "textarea",
        "rich_text",
        "number",
        "toggle",
        "date",
        "datetime",
        "select",
        "location",
        "relationship",
        "image",
        "file",
        "json",
    }

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    definition = models.ForeignKey(
        ContentTypeDefinition, on_delete=models.CASCADE, related_name="fields"
    )
    field_key = models.CharField(max_length=63, validators=[content_identifier_validator])
    label = models.CharField(max_length=120)
    description = models.TextField(blank=True, default="")
    field_kind = models.CharField(max_length=24, choices=[(kind, kind) for kind in FIELD_KINDS])
    order = models.PositiveSmallIntegerField(default=0)
    required = models.BooleanField(default=False)
    nullable = models.BooleanField(default=False)
    default_value = models.JSONField(null=True, blank=True)
    validation = models.JSONField(default=dict, blank=True)
    presentation = models.JSONField(default=dict, blank=True)
    indexed = models.BooleanField(default=False)
    unique = models.BooleanField(default=False)
    read_permission = models.CharField(max_length=64, default="content.read")
    write_permission = models.CharField(max_length=64, default="content.write")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["definition", "field_key"], name="sitecontent_field_key_uq"
            ),
        ]
        ordering = ["definition_id", "order", "field_key"]

    def clean(self) -> None:  # noqa: C901 - closed schema validation dispatch
        super().clean()
        if self.field_kind not in self.FIELD_KINDS:
            raise ValidationError({"field_kind": "field_kind_invalid"})
        validate_closed_mapping(
            self.validation,
            allowed_keys=self.VALIDATION_KEYS,
            error_code="field_validation_key_invalid",
        )
        validate_closed_mapping(
            self.presentation,
            allowed_keys=self.PRESENTATION_KEYS,
            error_code="field_presentation_key_invalid",
        )
        renderer = self.presentation.get("renderer")
        if renderer and renderer not in self.RENDERERS:
            raise ValidationError({"presentation": "field_renderer_invalid"})
        if self.required and self.nullable:
            raise ValidationError({"nullable": "required_field_cannot_be_nullable"})
        minimum = self.validation.get("minimum")
        maximum = self.validation.get("maximum")
        if minimum is not None and maximum is not None:
            try:
                if Decimal(str(minimum)) > Decimal(str(maximum)):
                    raise ValidationError("field_validation_bound_invalid")
            except (InvalidOperation, ValueError):
                raise ValidationError("field_validation_bound_invalid") from None
        if "minLength" in self.validation or "maxLength" in self.validation:
            min_length = self.validation.get("minLength", 0)
            max_length = self.validation.get("maxLength", 20_000)
            if (
                not isinstance(min_length, int)
                or isinstance(min_length, bool)
                or not isinstance(max_length, int)
                or isinstance(max_length, bool)
                or min_length < 0
                or max_length > 20_000
                or min_length > max_length
            ):
                raise ValidationError("field_validation_bound_invalid")
        if "maximumItems" in self.validation:
            maximum_items = self.validation["maximumItems"]
            if (
                not isinstance(maximum_items, int)
                or isinstance(maximum_items, bool)
                or not 1 <= maximum_items <= 50
            ):
                raise ValidationError("field_validation_bound_invalid")
        if "maximumDepth" in self.validation:
            maximum_depth = self.validation["maximumDepth"]
            allowed_maximum = 2 if self.field_kind in {"reference", "references"} else 8
            if (
                not isinstance(maximum_depth, int)
                or isinstance(maximum_depth, bool)
                or not 1 <= maximum_depth <= allowed_maximum
            ):
                raise ValidationError("field_validation_bound_invalid")
        relationship_keys = {"targetType", "deletionPolicy"}
        if relationship_keys & set(self.validation):
            if self.field_kind not in {"reference", "references"}:
                raise ValidationError("field_relationship_invalid")
            target_type = self.validation.get("targetType")
            deletion_policy = self.validation.get("deletionPolicy", "restrict")
            maximum_depth = self.validation.get("maximumDepth", 2)
            if (
                not isinstance(target_type, str)
                or not re.fullmatch(CONTENT_TYPE_KEY_PATTERN, target_type)
                or deletion_policy not in {"restrict", "detach", "cascade_soft"}
                or not isinstance(maximum_depth, int)
                or isinstance(maximum_depth, bool)
                or not 1 <= maximum_depth <= 2
            ):
                raise ValidationError("field_relationship_invalid")
        if self.default_value is not None:
            self.validate_value(self.default_value)

    def save(self, *args, **kwargs):
        if self.definition_id:
            status_value = (
                ContentTypeDefinition.objects.filter(pk=self.definition_id)
                .values_list("status", flat=True)
                .first()
            )
            if status_value == ContentTypeDefinition.Status.PUBLISHED:
                raise ValidationError("published_definition_immutable")
        self.full_clean()
        return super().save(*args, **kwargs)

    def validate_value(self, value) -> None:  # noqa: C901 - closed field-kind dispatch
        if value is None:
            if self.required and not self.nullable:
                raise ValidationError({self.field_key: "required_value_missing"})
            return
        kind = self.field_kind
        if kind in {"short_text", "long_text", "slug", "url", "email", "enum"}:
            if not isinstance(value, str):
                raise ValidationError({self.field_key: "field_value_type_invalid"})
            maximum = int(self.validation.get("maxLength", 20_000 if kind == "long_text" else 500))
            minimum = int(self.validation.get("minLength", 0))
            if not minimum <= len(value) <= maximum:
                raise ValidationError({self.field_key: "field_value_length_invalid"})
            if kind == "slug" and not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", value):
                raise ValidationError({self.field_key: "field_value_slug_invalid"})
            if kind == "url":
                url_validator(value)
            if kind == "email":
                email_validator(value)
            if kind == "enum" and value not in self.validation.get("choices", []):
                raise ValidationError({self.field_key: "field_value_choice_invalid"})
        elif kind == "rich_text":
            validate_structured_rich_text(value)
        elif kind == "integer":
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValidationError({self.field_key: "field_value_type_invalid"})
        elif kind == "decimal":
            try:
                Decimal(str(value))
            except (InvalidOperation, ValueError):
                raise ValidationError({self.field_key: "field_value_type_invalid"}) from None
        elif kind == "boolean" and not isinstance(value, bool):
            raise ValidationError({self.field_key: "field_value_type_invalid"})
        elif kind == "date":
            try:
                date.fromisoformat(value) if isinstance(value, str) else value.isoformat()
            except (AttributeError, ValueError):
                raise ValidationError({self.field_key: "field_value_type_invalid"}) from None
        elif kind == "datetime":
            try:
                parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
                if parsed.tzinfo is None:
                    raise ValueError
            except (AttributeError, ValueError):
                raise ValidationError({self.field_key: "field_value_type_invalid"}) from None
        elif kind in {"reference", "image", "file"}:
            try:
                uuid.UUID(str(value))
            except (TypeError, ValueError):
                raise ValidationError({self.field_key: "field_value_type_invalid"}) from None
        elif kind == "references":
            maximum_items = int(self.validation.get("maximumItems", 50))
            if not isinstance(value, list) or len(value) > maximum_items:
                raise ValidationError({self.field_key: "field_value_type_invalid"})
            for item in value:
                try:
                    uuid.UUID(str(item))
                except (TypeError, ValueError):
                    raise ValidationError({self.field_key: "field_value_type_invalid"}) from None
        elif kind in {"location", "json_object"} and not isinstance(value, dict):
            raise ValidationError({self.field_key: "field_value_type_invalid"})

        if kind in {"integer", "decimal"}:
            numeric = Decimal(str(value))
            if "minimum" in self.validation and numeric < Decimal(str(self.validation["minimum"])):
                raise ValidationError({self.field_key: "field_value_minimum_invalid"})
            if "maximum" in self.validation and numeric > Decimal(str(self.validation["maximum"])):
                raise ValidationError({self.field_key: "field_value_maximum_invalid"})


class WorkflowDefinition(models.Model):
    ALLOWED_STATES = {"draft", "in_review", "scheduled", "published", "archived", "deleted"}
    ALLOWED_ACTIONS = {
        "submit_review",
        "return_draft",
        "schedule",
        "publish",
        "archive",
        "restore",
        "delete",
    }
    TRANSITION_KEYS = {"action", "from", "to", "permission", "schedulable"}

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    definition = models.OneToOneField(
        ContentTypeDefinition, on_delete=models.CASCADE, related_name="workflow"
    )
    states = models.JSONField(default=list)
    initial_state = models.CharField(max_length=24, default="draft")
    transitions = models.JSONField(default=list)

    def clean(self) -> None:
        super().clean()
        if (
            not isinstance(self.states, list)
            or not self.states
            or len(self.states) > len(self.ALLOWED_STATES)
            or len(self.states) != len(set(self.states))
            or any(state not in self.ALLOWED_STATES for state in self.states)
            or self.initial_state not in self.states
        ):
            raise ValidationError({"states": "workflow_state_invalid"})
        if not isinstance(self.transitions, list) or len(self.transitions) > 32:
            raise ValidationError({"transitions": "workflow_transition_invalid"})
        action_sources: set[tuple[str, str]] = set()
        for item in self.transitions:
            if not isinstance(item, dict) or set(item) - self.TRANSITION_KEYS:
                raise ValidationError({"transitions": "workflow_transition_invalid"})
            sources = item.get("from")
            if (
                item.get("action") not in self.ALLOWED_ACTIONS
                or not isinstance(sources, list)
                or not sources
                or any(source not in self.states for source in sources)
                or item.get("to") not in self.states
                or not re.fullmatch(r"content\.[a-z_]{2,48}", str(item.get("permission", "")))
            ):
                raise ValidationError({"transitions": "workflow_state_invalid"})
            action = item["action"]
            schedulable = item.get("schedulable", False)
            if not isinstance(schedulable, bool) or (
                (action == "schedule" or item["to"] == "scheduled") != schedulable
            ):
                raise ValidationError({"transitions": "workflow_schedule_invalid"})
            for source in sources:
                key = (source, action)
                if key in action_sources:
                    raise ValidationError({"transitions": "workflow_transition_conflict"})
                action_sources.add(key)


class ContentRecord(SiteOwnedModel):
    class State(models.TextChoices):
        DRAFT = "draft", "Draft"
        PUBLISHED = "published", "Published"
        SCHEDULED = "scheduled", "Scheduled"
        ARCHIVED = "archived", "Archived"
        IN_REVIEW = "in_review", "In review"
        DELETED = "deleted", "Deleted"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    content_type = models.SlugField(max_length=64)
    slug = models.SlugField(max_length=160)
    title = models.CharField(max_length=240)
    excerpt = models.TextField(blank=True, default="")
    body = models.TextField(blank=True, default="")
    metadata = models.JSONField(default=dict, blank=True)
    state = models.CharField(max_length=16, choices=State.choices, default=State.DRAFT)
    publish_at = models.DateTimeField(null=True, blank=True)
    schedule_timezone = models.CharField(max_length=64, blank=True, default="")
    published_at = models.DateTimeField(null=True, blank=True)
    sitemap_include = models.BooleanField(default=True)
    search_visible = models.BooleanField(default=True)
    version = models.PositiveIntegerField(default=1)
    definition = models.ForeignKey(
        ContentTypeDefinition,
        on_delete=models.PROTECT,
        related_name="records",
        null=True,
        blank=True,
    )
    schema_version = models.PositiveIntegerField(default=1, validators=[MinValueValidator(1)])
    values = models.JSONField(default=dict, blank=True)
    deleted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["site_id", "content_type", "slug"], name="sitecontent_record_slug_uq"
            ),
        ]
        indexes = [
            models.Index(fields=["site_id", "state", "publish_at"], name="sitecontent_publish_idx"),
            models.Index(
                fields=["site_id", "content_type", "updated_at"], name="sitecontent_type_idx"
            ),
        ]

    ALLOWED_TRANSITIONS = {
        State.DRAFT: {State.PUBLISHED, State.SCHEDULED, State.ARCHIVED},
        State.SCHEDULED: {State.DRAFT, State.PUBLISHED, State.ARCHIVED},
        State.PUBLISHED: {State.DRAFT, State.ARCHIVED},
        State.ARCHIVED: {State.DRAFT},
    }

    def clean_fields(self, exclude=None):
        # TextField.to_python would otherwise silently coerce native integers.
        if self.definition_id:
            validate_public_content({"excerpt": self.excerpt, "body": self.body})
        super().clean_fields(exclude=exclude)

    def workspace_snapshot(self):
        return workspace_record_snapshot({
            column: getattr(self, column)
            for column in {*WORKSPACE_SNAPSHOT_CONTEXT.values(), "values", "excerpt", "body"}
        })

    def version_snapshot(self):
        # Static/unmanaged callers retain their pre-workspace values-only history.
        return self.workspace_snapshot() if self.definition_id else self.values

    def clean(self) -> None:  # noqa: C901 - canonical record invariant aggregation
        super().clean()
        if self.definition_id:
            validate_public_content({"excerpt": self.excerpt, "body": self.body})
        if self.definition_id:
            if (
                self.definition.site_id != self.site_id
                or self.definition.type_key != self.content_type
            ):
                raise ValidationError({"definition": "record_definition_scope_invalid"})
            if self.definition.status != ContentTypeDefinition.Status.PUBLISHED:
                raise ValidationError({"definition": "record_definition_not_published"})
            if self.schema_version != self.definition.version:
                raise ValidationError({"schema_version": "record_schema_version_invalid"})
        if not isinstance(self.values, dict) or len(self.values) > 128:
            raise ValidationError({"values": "record_values_invalid"})
        if self.definition_id:
            fields = list(self.definition.fields.all())
            declared = {field.field_key: field for field in fields}
            unknown = set(self.values) - set(declared)
            if unknown:
                raise ValidationError({"values": "record_unknown_field"})
            for field in fields:
                if field.field_key not in self.values:
                    if field.required and field.default_value is None:
                        raise ValidationError({field.field_key: "required_value_missing"})
                    continue
                field.validate_value(self.values[field.field_key])
        if self.state == self.State.SCHEDULED:
            if self.publish_at is None or self.publish_at <= timezone.now():
                raise ValidationError(
                    {"publish_at": "Scheduled content requires a future publication time."}
                )
            try:
                ZoneInfo(self.schedule_timezone)
            except (ZoneInfoNotFoundError, ValueError):
                raise ValidationError("schedule_timezone_invalid") from None
        elif self.schedule_timezone:
            raise ValidationError("schedule_timezone_without_schedule")

    def create_revision(self, actor_ref: str = "") -> ContentRevision:
        if self._state.adding:
            raise ValidationError("Content must be saved before creating a revision.")
        revision = (
            self.revisions.order_by("-revision").values_list("revision", flat=True).first() or 0
        ) + 1
        snapshot = self.workspace_snapshot() if self.definition_id else {
            "title": self.title, "excerpt": self.excerpt, "body": self.body,
            "metadata": self.metadata, "values": self.values, "state": self.state,
            "publishAt": self.publish_at.isoformat() if self.publish_at else None,
            "scheduleTimezone": self.schedule_timezone or None,
            "sitemapInclude": self.sitemap_include, "searchVisible": self.search_visible,
            "version": self.version,
        }
        return ContentRevision.objects.create(
            content=self,
            revision=revision,
            actor_ref=actor_ref,
            snapshot=snapshot,
            snapshot_sha256=_snapshot_digest(snapshot),
            schema_version=self.schema_version,
            action="transition",
        )

    def transition_to(
        self, state: str, *, actor_ref: str = "", publish_at=None, timezone_name: str = ""
    ) -> ContentRevision | None:
        with transaction.atomic():
            begin_workspace_policy_effect()
            if state == self.state:
                return None
            if state not in self.ALLOWED_TRANSITIONS.get(self.state, set()):
                raise ValidationError(
                    {"state": f"Transition from {self.state} to {state} is not allowed."}
                )
            revision = self.create_revision(actor_ref=actor_ref)
            self.state = state
            self.publish_at = publish_at if state == self.State.SCHEDULED else None
            self.schedule_timezone = timezone_name if state == self.State.SCHEDULED else ""
            self.published_at = (
                timezone.now() if state == self.State.PUBLISHED else self.published_at
            )
            self.version += 1
            self.full_clean()
            self.save(
                update_fields=[
                    "state",
                    "publish_at",
                    "schedule_timezone",
                    "published_at",
                    "version",
                    "updated_at",
                ]
            )
            return revision

    def update_values(self, values: dict, *, expected_version: int, actor_ref: str = "",
                      public_content: dict | None = None) -> None:
        if not isinstance(values, dict) or len(values) > 128:
            raise ValidationError({"values": "record_values_invalid"})
        if public_content is not None:
            validate_public_content(public_content)
        with transaction.atomic():
            begin_workspace_policy_effect()
            current = type(self).objects.select_for_update().get(pk=self.pk)
            if current.version != expected_version:
                raise ValidationError("content_version_conflict")
            ContentRecordVersion.objects.create(
                record=current,
                version=current.version,
                schema_version=current.schema_version,
                snapshot=current.version_snapshot(),
                snapshot_sha256=_snapshot_digest(current.version_snapshot()),
                actor_ref=actor_ref,
                action="update",
            )
            current.values = values
            if public_content is not None:
                current.excerpt = public_content["excerpt"]
                current.body = public_content["body"]
            current.version += 1
            current.full_clean()
            current.save(update_fields=["values", "excerpt", "body", "version", "updated_at"])
            current.refresh_from_db()  # Include PostgreSQL policy-trigger state changes.
            self.state, self.publish_at = current.state, current.publish_at
            self.schedule_timezone = current.schedule_timezone
            self.values = current.values
            self.excerpt, self.body = current.excerpt, current.body
            self.version = current.version

    def transition_action(
        self,
        action: str,
        *,
        expected_version: int,
        actor_ref: str = "",
        publish_at=None,
        timezone_name: str = "",
    ) -> None:
        with transaction.atomic():
            begin_workspace_policy_effect()
            # PostgreSQL rejects FOR UPDATE when an outer join reaches the
            # nullable definition relation. Lock only the record row, then
            # resolve the immutable definition inside the same transaction.
            current = type(self).objects.select_for_update().get(pk=self.pk)
            if current.version != expected_version:
                raise ValidationError("content_version_conflict")
            if not current.definition_id:
                raise ValidationError("record_definition_required")
            workflow = WorkflowDefinition.objects.filter(definition=current.definition).first()
            if workflow is None:
                raise ValidationError("workflow_unavailable")
            transition_spec = next(
                (
                    item
                    for item in workflow.transitions
                    if item.get("action") == action and current.state in item.get("from", [])
                ),
                None,
            )
            if transition_spec is None:
                raise ValidationError("content_transition_invalid")
            destination = transition_spec["to"]
            if destination == self.State.DELETED:
                current._apply_incoming_deletion_policies(actor_ref=actor_ref)
            ContentRecordVersion.objects.create(
                record=current,
                version=current.version,
                schema_version=current.schema_version,
                snapshot=current.version_snapshot(),
                snapshot_sha256=_snapshot_digest(current.version_snapshot()),
                actor_ref=actor_ref,
                action=action,
            )
            current.state = destination
            current.publish_at = publish_at if destination == self.State.SCHEDULED else None
            current.schedule_timezone = timezone_name if destination == self.State.SCHEDULED else ""
            if destination == self.State.PUBLISHED:
                current.published_at = timezone.now()
            if destination == self.State.DELETED:
                current.deleted_at = timezone.now()
            current.version += 1
            current.full_clean()
            current.save(
                update_fields=[
                    "state",
                    "publish_at",
                    "schedule_timezone",
                    "published_at",
                    "deleted_at",
                    "version",
                    "updated_at",
                ]
            )
            self.state = current.state
            self.version = current.version
            self.deleted_at = current.deleted_at

    def _apply_incoming_deletion_policies(
        self,
        *,
        actor_ref: str,
        visited: set[uuid.UUID] | None = None,
        depth: int = 0,
    ) -> None:
        begin_workspace_policy_effect()
        visited = set(visited or ())
        if self.pk in visited or depth > 2:
            raise ValidationError("relationship_delete_depth_invalid")
        visited.add(self.pk)
        incoming = ContentRelationship.objects.select_for_update().filter(target=self)
        if incoming.filter(deletion_policy="restrict").exists():
            raise ValidationError("relationship_delete_restricted")
        incoming.filter(deletion_policy="detach").delete()
        cascading = list(
            incoming.filter(deletion_policy="cascade_soft")
            .select_related("source")
            .order_by("source_id")[:51]
        )
        if len(cascading) > 50:
            raise ValidationError("relationship_cardinality_invalid")
        for relationship in cascading:
            if depth >= relationship.maximum_depth:
                raise ValidationError("relationship_delete_depth_invalid")
            source = type(self).objects.select_for_update().get(pk=relationship.source_id)
            if source.state == self.State.DELETED:
                continue
            source._apply_incoming_deletion_policies(
                actor_ref=actor_ref,
                visited=visited,
                depth=depth + 1,
            )
            ContentRecordVersion.objects.create(
                record=source,
                version=source.version,
                schema_version=source.schema_version,
                snapshot=source.version_snapshot(),
                snapshot_sha256=_snapshot_digest(source.version_snapshot()),
                actor_ref=actor_ref,
                action="cascade_delete",
            )
            source.state = self.State.DELETED
            source.deleted_at = timezone.now()
            source.publish_at = None
            source.schedule_timezone = ""
            source.version += 1
            source.full_clean()
            source.save(
                update_fields=[
                    "state",
                    "deleted_at",
                    "publish_at",
                    "schedule_timezone",
                    "version",
                    "updated_at",
                ]
            )

    def restore_version(
        self, version: int, *, expected_version: int, actor_ref: str = ""
    ) -> ContentRecord:
        with transaction.atomic():
            begin_workspace_policy_effect()
            current = type(self).objects.select_for_update().get(pk=self.pk)
            if current.version != expected_version:
                raise ValidationError("content_version_conflict")
            restored = ContentRecordVersion.objects.get(record=current, version=version)
            ContentRecordVersion.objects.create(
                record=current,
                version=current.version,
                schema_version=current.schema_version,
                snapshot=current.version_snapshot(),
                snapshot_sha256=_snapshot_digest(current.version_snapshot()),
                actor_ref=actor_ref,
                action="restore",
                restored_from_version=version,
            )
            if current.definition_id:
                current.values, public_content, _mode = read_workspace_snapshot(restored.snapshot)
            else:
                # Unmanaged native history has never restored publication text.
                current.values = restored.snapshot.get("values", restored.snapshot)
                public_content = None
            if public_content is not None:
                current.excerpt = public_content["excerpt"]
                current.body = public_content["body"]
            current.version += 1
            current.full_clean()
            current.save(update_fields=["values", "excerpt", "body", "version", "updated_at"])
            current.refresh_from_db()  # Include PostgreSQL policy-trigger state changes.
            self.state, self.publish_at = current.state, current.publish_at
            self.schedule_timezone = current.schedule_timezone
            self.values = current.values
            self.excerpt, self.body = current.excerpt, current.body
            self.version = current.version
            return self

    def soft_delete(self, *, expected_version: int, actor_ref: str = "") -> None:
        self.transition_action("delete", expected_version=expected_version, actor_ref=actor_ref)


class ContentRevision(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    content = models.ForeignKey(ContentRecord, on_delete=models.CASCADE, related_name="revisions")
    revision = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    snapshot = models.JSONField(default=dict)
    actor_ref = models.CharField(max_length=200, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    schema_version = models.PositiveIntegerField(default=1, validators=[MinValueValidator(1)])
    snapshot_sha256 = models.CharField(
        max_length=64, blank=True, default="", validators=[sha256_validator]
    )
    action = models.CharField(max_length=32, blank=True, default="update")
    restored_from_version = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["content", "revision"], name="sitecontent_revision_uq"),
        ]
        ordering = ["content_id", "revision"]

    def clean(self) -> None:
        super().clean()
        if not isinstance(self.snapshot, dict) or len(self.snapshot) > 128:
            raise ValidationError("content_version_snapshot_invalid")
        try:
            encoded = json.dumps(
                self.snapshot, sort_keys=True, separators=(",", ":"), ensure_ascii=False
            ).encode()
        except (TypeError, ValueError):
            raise ValidationError("content_version_snapshot_invalid") from None
        if len(encoded) > 1024 * 1024:
            raise ValidationError("content_version_snapshot_invalid")
        digest = hashlib.sha256(encoded).hexdigest()
        if self.snapshot_sha256 and self.snapshot_sha256 != digest:
            raise ValidationError("content_version_digest_invalid")
        self.snapshot_sha256 = digest

    def save(self, *args, **kwargs):
        if self.pk and type(self).objects.filter(pk=self.pk).exists():
            raise ValidationError("content_version_immutable")
        # Empty legacy snapshots are valid JSON; leave uniqueness/constraint races to
        # PostgreSQL so concurrent revision inserts preserve their IntegrityError contract.
        self.full_clean(exclude={"snapshot"}, validate_unique=False, validate_constraints=False)
        return super().save(*args, **kwargs)

    def diff_values(self, other: dict) -> dict[str, list[str]]:
        current = (
            read_workspace_snapshot(self.snapshot)[0]
            if self.content.definition_id
            else self.snapshot.get("values", self.snapshot)
        )
        if (
            not isinstance(current, dict)
            or not isinstance(other, dict)
            or len(current) > 128
            or len(other) > 128
        ):
            raise ValidationError("content_version_diff_invalid")
        current_keys = set(current)
        other_keys = set(other)
        return {
            "added": sorted(other_keys - current_keys),
            "removed": sorted(current_keys - other_keys),
            "changed": sorted(
                key for key in current_keys & other_keys if current[key] != other[key]
            ),
        }


def _snapshot_digest(snapshot: dict) -> str:
    encoded = json.dumps(
        snapshot, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode()
    return hashlib.sha256(encoded).hexdigest()


class ContentRecordVersionManager(models.Manager):
    @staticmethod
    def _translate(kwargs):
        kwargs = dict(kwargs)
        if "record" in kwargs:
            kwargs["content"] = kwargs.pop("record")
        if "version" in kwargs:
            kwargs["revision"] = kwargs.pop("version")
        return kwargs

    def create(self, **kwargs):
        return super().create(**self._translate(kwargs))

    def get(self, *args, **kwargs):
        return super().get(*args, **self._translate(kwargs))

    def filter(self, *args, **kwargs):
        return super().filter(*args, **self._translate(kwargs))


class ContentRecordVersion(ContentRevision):
    objects = ContentRecordVersionManager()

    class Meta:
        proxy = True

    @property
    def record(self):
        return self.content

    @property
    def record_id(self):
        return self.content_id


class ContentRelationship(SiteOwnedModel):
    DELETION_POLICIES = ("restrict", "detach", "cascade_soft")

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    source = models.ForeignKey(
        ContentRecord, on_delete=models.CASCADE, related_name="outgoing_relationships"
    )
    target = models.ForeignKey(
        ContentRecord, on_delete=models.PROTECT, related_name="incoming_relationships"
    )
    field_key = models.CharField(max_length=63, validators=[content_identifier_validator])
    order = models.PositiveSmallIntegerField(default=0)
    deletion_policy = models.CharField(
        max_length=16, choices=[(item, item) for item in DELETION_POLICIES], default="restrict"
    )
    target_type = models.CharField(
        max_length=63, blank=True, default="", validators=[content_type_key_validator]
    )
    maximum_items = models.PositiveSmallIntegerField(
        default=50, validators=[MinValueValidator(1), MaxValueValidator(50)]
    )
    maximum_depth = models.PositiveSmallIntegerField(
        default=2, validators=[MinValueValidator(1), MaxValueValidator(2)]
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["source", "field_key", "target"], name="sitecontent_relationship_uq"
            ),
            models.CheckConstraint(
                condition=~models.Q(source=models.F("target")), name="sitecontent_no_self_rel"
            ),
        ]
        ordering = ["source_id", "field_key", "order", "target_id"]

    def _would_create_cycle(self) -> bool:
        frontier = {self.target_id}
        visited: set[uuid.UUID] = set()
        for _depth in range(self.maximum_depth):
            if self.source_id in frontier:
                return True
            visited.update(frontier)
            next_ids = ContentRelationship.objects.filter(
                site_id=self.site_id,
                source_id__in=frontier,
            )
            if self.pk:
                next_ids = next_ids.exclude(pk=self.pk)
            frontier = set(next_ids.values_list("target_id", flat=True)) - visited
            if not frontier:
                return False
        return self.source_id in frontier

    def clean(self) -> None:
        super().clean()
        if self.source_id and self.target_id:
            if (
                self.source_id == self.target_id
                or self.site_id != self.source.site_id
                or self.site_id != self.target.site_id
            ):
                raise ValidationError("relationship_scope_invalid")
            if self.target.deleted_at is not None:
                raise ValidationError("relationship_target_deleted")
            if self.target_type and self.target.content_type != self.target_type:
                raise ValidationError("relationship_target_type_invalid")
            existing = ContentRelationship.objects.filter(
                source=self.source, field_key=self.field_key
            )
            if self.pk:
                existing = existing.exclude(pk=self.pk)
            if existing.count() >= self.maximum_items:
                raise ValidationError("relationship_cardinality_invalid")
            if self._would_create_cycle():
                raise ValidationError("relationship_cycle_invalid")

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)


class SavedView(SiteOwnedModel):
    VISIBILITIES = ("private", "role_shared")
    QUERY_KEYS = {"filters", "sort", "fields", "expand", "limit"}
    FILTER_KEYS = {"field", "operator", "value"}
    OPERATORS = {"eq", "ne", "contains", "starts_with", "in", "lt", "lte", "gt", "gte", "is_null"}
    SHARED_ROLES = {"owner", "admin", "editor", "viewer"}
    BUILTIN_FIELDS = {"id", "slug", "title", "state", "created_at", "updated_at", "published_at"}

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    definition = models.ForeignKey(
        ContentTypeDefinition, on_delete=models.CASCADE, related_name="saved_views"
    )
    owner_ref = models.CharField(max_length=200)
    title = models.CharField(max_length=120)
    query = models.JSONField(default=dict)
    visibility = models.CharField(
        max_length=16, choices=[(item, item) for item in VISIBILITIES], default="private"
    )
    shared_roles = models.JSONField(default=list, blank=True)
    schema_version = models.PositiveIntegerField(default=1)
    lock_version = models.PositiveIntegerField(default=1)

    def clean(self) -> None:
        super().clean()
        if self.definition_id and self.definition.site_id != self.site_id:
            raise ValidationError("saved_view_scope_invalid")
        if self.definition_id and self.schema_version != self.definition.version:
            raise ValidationError("saved_view_schema_invalid")
        if not isinstance(self.query, dict) or set(self.query) - self.QUERY_KEYS:
            raise ValidationError("saved_view_query_invalid")
        declared = (
            {field.field_key: field.field_kind for field in self.definition.fields.all()}
            if self.definition_id
            else {}
        )
        allowed_fields = self.BUILTIN_FIELDS | set(declared)
        filters = self.query.get("filters", [])
        if not isinstance(filters, list) or len(filters) > 16:
            raise ValidationError("saved_view_query_invalid")
        for item in filters:
            if (
                not isinstance(item, dict)
                or set(item) != self.FILTER_KEYS
                or item.get("operator") not in self.OPERATORS
                or item.get("field") not in allowed_fields
            ):
                raise ValidationError("saved_view_query_invalid")
        sorts = self.query.get("sort", [])
        fields = self.query.get("fields", [])
        expands = self.query.get("expand", [])
        limit = self.query.get("limit", 25)
        if (
            not isinstance(sorts, list)
            or len(sorts) > 4
            or any(
                not isinstance(item, str) or item.removeprefix("-") not in allowed_fields
                for item in sorts
            )
            or not isinstance(fields, list)
            or len(fields) > 64
            or len(fields) != len(set(fields))
            or any(item not in allowed_fields for item in fields)
            or not isinstance(expands, list)
            or len(expands) > 4
            or len(expands) != len(set(expands))
            or any(declared.get(item) not in {"reference", "references"} for item in expands)
            or not isinstance(limit, int)
            or isinstance(limit, bool)
            or not 1 <= limit <= 100
        ):
            raise ValidationError("saved_view_query_invalid")
        if (
            not isinstance(self.shared_roles, list)
            or len(self.shared_roles) > len(self.SHARED_ROLES)
            or len(self.shared_roles) != len(set(self.shared_roles))
            or any(role not in self.SHARED_ROLES for role in self.shared_roles)
            or (self.visibility == "private" and self.shared_roles)
            or (self.visibility == "role_shared" and not self.shared_roles)
        ):
            raise ValidationError("saved_view_roles_invalid")


class AssetBinding(SiteOwnedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    record = models.ForeignKey(
        ContentRecord, on_delete=models.CASCADE, related_name="asset_bindings"
    )
    asset = models.ForeignKey(
        "MediaAsset", on_delete=models.PROTECT, related_name="content_bindings"
    )
    field_key = models.CharField(max_length=63, validators=[content_identifier_validator])
    order = models.PositiveSmallIntegerField(default=0)
    alt_text = models.CharField(max_length=500, blank=True, default="")
    caption = models.TextField(blank=True, default="")
    credit = models.CharField(max_length=500, blank=True, default="")
    focal_x = models.DecimalField(max_digits=5, decimal_places=4, null=True, blank=True)
    focal_y = models.DecimalField(max_digits=5, decimal_places=4, null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["record", "field_key", "asset"], name="sitecontent_asset_binding_uq"
            ),
        ]
        ordering = ["record_id", "field_key", "order"]

    def clean(self) -> None:
        super().clean()
        if self.record_id and self.asset_id:
            if self.site_id != self.record.site_id or self.site_id != self.asset.site_id:
                raise ValidationError("asset_binding_scope_invalid")
            if self.asset.media_type.startswith("image/") and not self.alt_text.strip():
                raise ValidationError("asset_alt_text_required")


class WorkspaceJob(SiteOwnedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    definition = models.ForeignKey(ContentTypeDefinition, on_delete=models.PROTECT)
    requester_ref = models.CharField(max_length=200)
    request_digest = models.CharField(max_length=64, validators=[sha256_validator])
    idempotency_key = models.CharField(max_length=128)
    schema_version = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    error_code = models.CharField(max_length=64, blank=True, default="")
    counters = models.JSONField(default=dict, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        abstract = True

    def clean(self) -> None:
        super().clean()
        if self.definition_id and self.definition.site_id != self.site_id:
            raise ValidationError("workspace_job_scope_invalid")
        validate_closed_mapping(
            self.counters,
            allowed_keys={"total", "valid", "invalid", "created", "updated", "skipped", "review"},
            error_code="job_counters_invalid",
        )


class ImportJob(WorkspaceJob):
    STATUSES = (
        "uploaded",
        "parsing",
        "mapped",
        "validated",
        "review_required",
        "committing",
        "completed",
        "failed",
        "cancelled",
    )
    source_sha256 = models.CharField(max_length=64, validators=[sha256_validator])
    source_format = models.CharField(
        max_length=8, choices=(("json", "JSON"), ("csv", "CSV")), default="json"
    )
    source_object_key = models.CharField(max_length=500, blank=True, default="")
    status = models.CharField(
        max_length=24, choices=[(item, item) for item in STATUSES], default="uploaded"
    )
    mapping = models.JSONField(default=dict, blank=True)
    duplicate_policy = models.CharField(max_length=16, default="review")
    atomic_policy = models.CharField(max_length=16, default="all_or_nothing")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["site_id", "idempotency_key"], name="sitecontent_import_replay_uq"
            ),
        ]

    TRANSITIONS = {
        "uploaded": {"parsing", "cancelled", "failed"},
        "parsing": {"mapped", "failed", "cancelled"},
        "mapped": {"validated", "review_required", "failed", "cancelled"},
        "validated": {"committing", "cancelled", "failed"},
        "review_required": {"validated", "cancelled", "failed"},
        "committing": {"completed", "failed"},
        "completed": set(),
        "failed": set(),
        "cancelled": set(),
    }

    def transition_status(self, destination: str) -> None:
        if destination not in self.TRANSITIONS.get(self.status, set()):
            if self.status in {"completed", "failed", "cancelled"}:
                raise ValidationError("content_job_terminal")
            raise ValidationError("content_job_transition_invalid")
        self.status = destination
        if destination in {"completed", "failed", "cancelled"}:
            self.completed_at = timezone.now()
        self.full_clean()
        self.save(update_fields=["status", "completed_at", "updated_at"])


class ImportRowOutcome(SiteOwnedModel):
    ACTIONS = ("create", "update", "skip", "review", "reject")
    ISSUE_KEYS = {"field", "code"}

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    job = models.ForeignKey(ImportJob, on_delete=models.CASCADE, related_name="row_outcomes")
    ordinal = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    source_row_sha256 = models.CharField(max_length=64, validators=[sha256_validator])
    proposed_action = models.CharField(max_length=16, choices=[(item, item) for item in ACTIONS])
    field_issues = models.JSONField(default=list, blank=True)
    exact_match_id = models.UUIDField(null=True, blank=True)
    candidate_ids = models.JSONField(default=list, blank=True)
    result_record_id = models.UUIDField(null=True, blank=True)
    result_version = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["job", "ordinal"], name="sitecontent_import_row_ordinal_uq"
            )
        ]
        ordering = ["job_id", "ordinal"]

    def clean(self) -> None:
        super().clean()
        if self.job_id and self.job.site_id != self.site_id:
            raise ValidationError("workspace_job_scope_invalid")
        if (
            not isinstance(self.field_issues, list)
            or len(self.field_issues) > 128
            or any(
                not isinstance(item, dict)
                or set(item) != self.ISSUE_KEYS
                or not re.fullmatch(r"[a-z][a-z0-9_]{1,62}", str(item.get("field", "")))
                or not re.fullmatch(r"[a-z][a-z0-9_]{1,62}", str(item.get("code", "")))
                for item in self.field_issues
            )
        ):
            raise ValidationError("import_row_issue_invalid")
        if not isinstance(self.candidate_ids, list) or len(self.candidate_ids) > 10:
            raise ValidationError("import_row_candidate_invalid")


class ExportJob(WorkspaceJob):
    STATUSES = ("queued", "running", "completed", "failed", "cancelled", "expired")
    status = models.CharField(
        max_length=16, choices=[(item, item) for item in STATUSES], default="queued"
    )
    format = models.CharField(
        max_length=8, choices=(("json", "JSON"), ("csv", "CSV")), default="json"
    )
    projection_digest = models.CharField(
        max_length=64, blank=True, default="", validators=[sha256_validator]
    )
    projection_fields = models.JSONField(default=list, blank=True)
    output_sha256 = models.CharField(
        max_length=64, blank=True, default="", validators=[sha256_validator]
    )
    encrypted_object_key = models.CharField(max_length=500, blank=True, default="")
    expires_at = models.DateTimeField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["site_id", "idempotency_key"], name="sitecontent_export_replay_uq"
            ),
        ]

    def clean(self) -> None:
        super().clean()
        if (
            not isinstance(self.projection_fields, list)
            or not 1 <= len(self.projection_fields) <= 64
            or len(self.projection_fields) != len(set(self.projection_fields))
            or any(
                not isinstance(item, str) or not content_identifier_validator.regex.fullmatch(item)
                for item in self.projection_fields
            )
        ):
            raise ValidationError("export_projection_invalid")


class WorkspaceAuditEvent(models.Model):
    ALLOWED_METADATA_KEYS = {
        "count",
        "sha256",
        "durationMs",
        "status",
        "errorCode",
        "version",
        "jobId",
    }

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    site_id = models.CharField(max_length=63, validators=[site_id_validator], db_index=True)
    actor_ref = models.CharField(max_length=200)
    object_type = models.CharField(max_length=64)
    object_ref = models.CharField(max_length=200)
    action = models.CharField(max_length=64)
    outcome = models.CharField(max_length=32)
    correlation_id = models.CharField(max_length=128, blank=True, default="")
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "id"]

    def clean(self) -> None:
        super().clean()
        validate_closed_mapping(
            self.metadata,
            allowed_keys=self.ALLOWED_METADATA_KEYS,
            error_code="audit_metadata_key_invalid",
        )

    def save(self, *args, **kwargs):
        if self.pk and type(self).objects.filter(pk=self.pk).exists():
            raise ValidationError("audit_event_immutable")
        self.full_clean()
        return super().save(*args, **kwargs)


class RedirectRule(SiteOwnedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    source_path = models.CharField(max_length=500, validators=[validate_local_path])
    target_path = models.CharField(max_length=500, validators=[validate_local_path])
    status_code = models.PositiveSmallIntegerField(
        choices=((301, "Permanent"), (302, "Temporary")), default=301
    )
    active = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["site_id", "source_path"], name="sitecontent_redirect_uq"
            )
        ]


class MediaAsset(SiteOwnedModel):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        UPLOADED = "uploaded", "Uploaded"
        INSPECTING = "inspecting", "Inspecting"
        ACCEPTED = "accepted", "Accepted"
        PROCESSING = "processing", "Processing"
        READY = "ready", "Ready"
        FAILED = "failed", "Failed"
        VALIDATED = "validated", "Validated"
        QUARANTINED = "quarantined", "Quarantined"
        REJECTED = "rejected", "Rejected"
        ARCHIVED = "archived", "Archived"
        DELETED = "deleted", "Deleted"
        SOFT_DELETED = "soft_deleted", "Soft deleted"
        PURGE_PLANNED = "purge_planned", "Purge planned"
        PURGED = "purged", "Purged"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    storage_key = models.CharField(max_length=500)
    original_name = models.CharField(max_length=255)
    media_type = models.CharField(max_length=127)
    byte_size = models.PositiveBigIntegerField(validators=[MinValueValidator(1)])
    sha256 = models.CharField(max_length=64, validators=[sha256_validator])
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING)
    owner_ref = models.CharField(max_length=200)
    attribution = models.TextField(blank=True, default="")
    retention_until = models.DateTimeField(null=True, blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    visibility = models.CharField(
        max_length=16,
        choices=(("private", "Private"), ("authenticated", "Authenticated"), ("public", "Public")),
        default="private",
    )
    lock_version = models.PositiveIntegerField(default=1, validators=[MinValueValidator(1)])
    current_object_version = models.PositiveIntegerField(
        default=1, validators=[MinValueValidator(1)]
    )
    authorization_epoch = models.PositiveIntegerField(default=1, validators=[MinValueValidator(1)])
    archived_at = models.DateTimeField(null=True, blank=True)
    deleted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["site_id", "storage_key"], name="sitecontent_media_key_uq"
            )
        ]
        indexes = [
            models.Index(fields=["site_id", "status", "created_at"], name="sitecontent_media_idx")
        ]

    def quarantine(self, reason_code: str) -> None:
        if self.status == self.Status.DELETED:
            raise ValidationError({"status": "Deleted media cannot return to quarantine."})
        if not re.fullmatch(r"[a-z][a-z0-9_]{2,63}", reason_code or ""):
            raise ValidationError(
                {"metadata": "A bounded machine-readable quarantine reason is required."}
            )
        self.status = self.Status.QUARANTINED
        self.metadata = {"metadataPolicy": "stripped", "quarantineReason": reason_code}
        self.save(update_fields=["status", "metadata", "updated_at"])

    def validate_variants(self, variants: list[dict], *, scanner_ref: str) -> list[MediaVariant]:
        if self.status != self.Status.QUARANTINED:
            raise ValidationError({"status": "Only quarantined media can be validated."})
        if not re.fullmatch(r"[A-Za-z0-9._:-]{3,128}", scanner_ref or ""):
            raise ValidationError({"metadata": "A valid scanner receipt is required."})
        if not 1 <= len(variants) <= 10:
            raise ValidationError(
                {"variants": "Between one and ten validated variants are required."}
            )
        with transaction.atomic():
            begin_workspace_policy_effect()
            created = []
            for item in variants:
                variant = MediaVariant(asset=self, **item)
                variant.full_clean()
                variant.save()
                created.append(variant)
            self.status = self.Status.VALIDATED
            self.metadata = {
                "metadataPolicy": "stripped",
                "scanStatus": "clean",
                "scannerRef": scanner_ref,
            }
            self.save(update_fields=["status", "metadata", "updated_at"])
        return created


class MediaVariant(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    asset = models.ForeignKey(MediaAsset, on_delete=models.CASCADE, related_name="variants")
    name = models.SlugField(max_length=64)
    storage_key = models.CharField(max_length=500)
    media_type = models.CharField(max_length=127)
    byte_size = models.PositiveBigIntegerField(validators=[MinValueValidator(1)])
    sha256 = models.CharField(max_length=64, validators=[sha256_validator])
    width = models.PositiveIntegerField(null=True, blank=True)
    height = models.PositiveIntegerField(null=True, blank=True)
    recipe_id = models.CharField(max_length=64, blank=True, default="legacy-safe-v1")
    recipe_version = models.PositiveIntegerField(default=1, validators=[MinValueValidator(1)])
    source_sha256 = models.CharField(max_length=64, blank=True, default="")
    processor_ref = models.CharField(max_length=128, blank=True, default="")
    inline_safe = models.BooleanField(default=False)
    duration_seconds = models.DecimalField(max_digits=10, decimal_places=3, null=True, blank=True)
    page_number = models.PositiveIntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["asset", "name"], name="sitecontent_variant_uq")
        ]

    def clean(self) -> None:
        super().clean()
        if self.source_sha256 and not re.fullmatch(SHA256_PATTERN, self.source_sha256):
            raise ValidationError({"source_sha256": "media_source_digest_invalid"})
        if self.inline_safe and not self.media_type.startswith("image/"):
            raise ValidationError({"inline_safe": "media_inline_type_invalid"})


class MediaObjectVersion(SiteOwnedModel):
    class InspectionState(models.TextChoices):
        UPLOADED = "uploaded", "Uploaded"
        INSPECTING = "inspecting", "Inspecting"
        ACCEPTED = "accepted", "Accepted"
        REJECTED = "rejected", "Rejected"
        FAILED = "failed", "Failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    asset = models.ForeignKey(MediaAsset, on_delete=models.PROTECT, related_name="object_versions")
    version = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    storage_key = models.CharField(max_length=500)
    sha256 = models.CharField(max_length=64, validators=[sha256_validator])
    byte_size = models.PositiveBigIntegerField(validators=[MinValueValidator(1)])
    detected_type = models.CharField(max_length=127)
    inspection_state = models.CharField(
        max_length=16, choices=InspectionState.choices, default=InspectionState.UPLOADED
    )
    scanner_ref = models.CharField(max_length=128, blank=True, default="")
    scanner_definitions_at = models.DateTimeField(null=True, blank=True)
    source_upload_ref = models.UUIDField(null=True, blank=True)
    replaces = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="replacements"
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["asset", "version"], name="sitecontent_media_object_version_uq"
            ),
            models.UniqueConstraint(
                fields=["site_id", "storage_key"], name="sitecontent_media_object_key_uq"
            ),
        ]

    def clean(self) -> None:
        super().clean()
        if self.asset_id and self.asset.site_id != self.site_id:
            raise ValidationError("media_object_scope_invalid")
        if self.replaces_id and (
            self.replaces.site_id != self.site_id
            or self.replaces.asset_id != self.asset_id
            or self.replaces.version >= self.version
        ):
            raise ValidationError("media_replacement_ancestry_invalid")


class MediaUploadSession(SiteOwnedModel):
    class Status(models.TextChoices):
        CREATED = "created", "Created"
        RECEIVING = "receiving", "Receiving"
        UPLOADED = "uploaded", "Uploaded"
        COMPLETED = "completed", "Completed"
        EXPIRED = "expired", "Expired"
        CANCELLED = "cancelled", "Cancelled"
        FAILED = "failed", "Failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    actor_ref = models.CharField(max_length=200)
    idempotency_key = models.CharField(max_length=128)
    expected_sha256 = models.CharField(max_length=64, validators=[sha256_validator])
    expected_bytes = models.PositiveBigIntegerField(validators=[MinValueValidator(1)])
    received_bytes = models.PositiveBigIntegerField(default=0)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.CREATED)
    lock_version = models.PositiveIntegerField(default=1, validators=[MinValueValidator(1)])
    expires_at = models.DateTimeField()
    completed_at = models.DateTimeField(null=True, blank=True)
    terminal_digest = models.CharField(max_length=64, blank=True, default="")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["site_id", "actor_ref", "idempotency_key"],
                name="sitecontent_media_upload_replay_uq",
            )
        ]
        indexes = [
            models.Index(fields=["site_id", "status", "expires_at"], name="media_upload_due_idx")
        ]

    def clean(self) -> None:
        super().clean()
        if self.received_bytes > self.expected_bytes:
            raise ValidationError("media_upload_length_invalid")
        if self.terminal_digest and not re.fullmatch(SHA256_PATTERN, self.terminal_digest):
            raise ValidationError("media_upload_terminal_digest_invalid")
        if self.status == self.Status.COMPLETED and not self.terminal_digest:
            raise ValidationError("media_upload_terminal_digest_missing")


class MediaUploadPart(SiteOwnedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    session = models.ForeignKey(MediaUploadSession, on_delete=models.CASCADE, related_name="parts")
    part_number = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(10_000)]
    )
    byte_size = models.PositiveBigIntegerField(validators=[MinValueValidator(1)])
    sha256 = models.CharField(max_length=64, validators=[sha256_validator])
    storage_key = models.CharField(max_length=500)
    completed_at = models.DateTimeField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["session", "part_number"], name="sitecontent_media_upload_part_uq"
            ),
            models.UniqueConstraint(
                fields=["site_id", "storage_key"], name="sitecontent_media_part_key_uq"
            ),
        ]
        indexes = [
            models.Index(fields=["site_id", "session", "part_number"], name="media_part_idx")
        ]

    def clean(self) -> None:
        super().clean()
        if self.session_id and self.session.site_id != self.site_id:
            raise ValidationError("media_upload_part_scope_invalid")
        if self.session_id and self.byte_size > self.session.expected_bytes:
            raise ValidationError("media_upload_part_length_invalid")


class MediaInspectionResult(SiteOwnedModel):
    DECISIONS = tuple((value, value.title()) for value in ("accepted", "rejected", "failed"))
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    object_version = models.ForeignKey(
        MediaObjectVersion, on_delete=models.PROTECT, related_name="inspection_results"
    )
    attempt = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(10)]
    )
    decision = models.CharField(max_length=16, choices=DECISIONS)
    safe_code = models.CharField(max_length=64)
    scanner_ref = models.CharField(max_length=128)
    decoder_ref = models.CharField(max_length=128)
    definitions_at = models.DateTimeField()
    observed_media_type = models.CharField(max_length=127)
    measurements = models.JSONField(default=dict)
    result_sha256 = models.CharField(max_length=64, validators=[sha256_validator])

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["object_version", "attempt"], name="sitecontent_media_inspection_uq"
            )
        ]

    def clean(self) -> None:
        super().clean()
        if self.object_version_id and self.object_version.site_id != self.site_id:
            raise ValidationError("media_inspection_scope_invalid")
        if not re.fullmatch(r"media_[a-z0-9_]{3,63}", self.safe_code or ""):
            raise ValidationError("media_inspection_code_invalid")
        validate_closed_mapping(
            self.measurements,
            allowed_keys={
                "pixels",
                "frames",
                "pages",
                "durationSeconds",
                "expandedBytes",
                "streams",
            },
            error_code="media_inspection_measurements_invalid",
            maximum_keys=6,
        )


class MediaDerivativeRecipe(models.Model):
    recipe_id = models.SlugField(max_length=64)
    version = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    output_media_type = models.CharField(max_length=127)
    processor_ref = models.CharField(max_length=128)
    parameters = models.JSONField(default=dict)
    recipe_sha256 = models.CharField(max_length=64, validators=[sha256_validator])
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["recipe_id", "version"], name="sitecontent_media_recipe_uq"
            )
        ]

    def clean(self) -> None:
        super().clean()
        validate_closed_mapping(
            self.parameters,
            allowed_keys={
                "width",
                "height",
                "fit",
                "quality",
                "page",
                "durationSeconds",
                "noUpscale",
                "stripMetadata",
            },
            error_code="media_recipe_parameters_invalid",
            maximum_keys=8,
        )
        if self.parameters.get("noUpscale") is not True:
            raise ValidationError("media_recipe_upscale_policy_invalid")
        if self.parameters.get("stripMetadata") is not True:
            raise ValidationError("media_recipe_metadata_policy_invalid")


class MediaMetadataRevision(SiteOwnedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    asset = models.ForeignKey(
        MediaAsset, on_delete=models.PROTECT, related_name="metadata_revisions"
    )
    revision = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    locale = models.CharField(max_length=32, default="en")
    alt_text = models.CharField(max_length=500, blank=True, default="")
    decorative = models.BooleanField(default=False)
    caption = models.TextField(blank=True, default="")
    transcript = models.TextField(blank=True, default="")
    credit = models.CharField(max_length=500, blank=True, default="")
    license_code = models.CharField(max_length=64, blank=True, default="")
    focal_x = models.DecimalField(max_digits=5, decimal_places=4, null=True, blank=True)
    focal_y = models.DecimalField(max_digits=5, decimal_places=4, null=True, blank=True)
    duration_seconds = models.DecimalField(max_digits=10, decimal_places=3, null=True, blank=True)
    page_count = models.PositiveIntegerField(null=True, blank=True)
    width = models.PositiveIntegerField(null=True, blank=True)
    height = models.PositiveIntegerField(null=True, blank=True)
    ordering_hint = models.PositiveIntegerField(default=0)
    actor_ref = models.CharField(max_length=200)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["asset", "revision", "locale"], name="sitecontent_media_metadata_uq"
            )
        ]

    def clean(self) -> None:
        super().clean()
        if self.asset_id and self.asset.site_id != self.site_id:
            raise ValidationError("media_metadata_scope_invalid")
        if self.decorative and self.alt_text:
            raise ValidationError("media_decorative_alt_conflict")
        if (
            not self.decorative
            and self.asset_id
            and self.asset.media_type.startswith("image/")
            and not self.alt_text.strip()
        ):
            raise ValidationError("media_alt_or_decorative_required")
        if (self.width is None) != (self.height is None):
            raise ValidationError("media_dimensions_invalid")
        if len(self.caption) > 10_000 or len(self.transcript) > 100_000:
            raise ValidationError("media_localized_metadata_too_large")


class MediaCollection(SiteOwnedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    title = models.CharField(max_length=120)
    owner_ref = models.CharField(max_length=200)
    visibility = models.CharField(
        max_length=16,
        choices=(("private", "Private"), ("role_shared", "Role shared")),
        default="private",
    )
    shared_roles = models.JSONField(default=list, blank=True)
    lock_version = models.PositiveIntegerField(default=1, validators=[MinValueValidator(1)])

    def clean(self) -> None:
        super().clean()
        allowed = {"owner", "admin", "editor", "viewer"}
        if (
            not isinstance(self.shared_roles, list)
            or len(self.shared_roles) != len(set(self.shared_roles))
            or any(role not in allowed for role in self.shared_roles)
            or (self.visibility == "private" and self.shared_roles)
            or (self.visibility == "role_shared" and not self.shared_roles)
        ):
            raise ValidationError("media_collection_roles_invalid")


class MediaCollectionMembership(SiteOwnedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    collection = models.ForeignKey(
        MediaCollection, on_delete=models.CASCADE, related_name="memberships"
    )
    asset = models.ForeignKey(
        MediaAsset, on_delete=models.CASCADE, related_name="collection_memberships"
    )
    order = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["collection", "asset"], name="sitecontent_media_collection_asset_uq"
            )
        ]

    def clean(self) -> None:
        super().clean()
        if (
            self.collection_id
            and self.asset_id
            and (self.site_id != self.collection.site_id or self.site_id != self.asset.site_id)
        ):
            raise ValidationError("media_collection_scope_invalid")


class MediaJob(SiteOwnedModel):
    JOB_KINDS = tuple(
        (kind, kind.title())
        for kind in ("inspect", "derive", "reconcile", "export", "expire", "purge")
    )
    STATUSES = tuple(
        (state, state.title())
        for state in (
            "queued",
            "leased",
            "running",
            "completed",
            "retryable",
            "failed",
            "cancelled",
        )
    )
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    asset = models.ForeignKey(
        MediaAsset, null=True, blank=True, on_delete=models.PROTECT, related_name="jobs"
    )
    kind = models.CharField(max_length=16, choices=JOB_KINDS)
    status = models.CharField(max_length=16, choices=STATUSES, default="queued")
    idempotency_key = models.CharField(max_length=128)
    request_digest = models.CharField(max_length=64, validators=[sha256_validator])
    attempt = models.PositiveSmallIntegerField(default=0)
    maximum_attempts = models.PositiveSmallIntegerField(
        default=3,
        validators=[MinValueValidator(1), MaxValueValidator(10)],
    )
    error_code = models.CharField(max_length=64, blank=True, default="")
    lease_expires_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    output_digest = models.CharField(max_length=64, blank=True, default="")
    available_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["site_id", "kind", "idempotency_key"],
                name="sitecontent_media_job_replay_uq",
            )
        ]

    def clean(self) -> None:
        super().clean()
        if self.asset_id and self.asset.site_id != self.site_id:
            raise ValidationError("media_job_scope_invalid")
        if self.attempt > self.maximum_attempts:
            raise ValidationError("media_job_attempt_invalid")
        if self.error_code and not re.fullmatch(r"media_[a-z0-9_]{3,63}", self.error_code):
            raise ValidationError("media_job_error_invalid")
        if self.output_digest and not re.fullmatch(SHA256_PATTERN, self.output_digest):
            raise ValidationError("media_job_output_invalid")
        if self.status == "completed" and not self.output_digest:
            raise ValidationError("media_job_output_missing")


class MediaRetentionHold(SiteOwnedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    asset = models.ForeignKey(MediaAsset, on_delete=models.PROTECT, related_name="retention_holds")
    reason_code = models.CharField(max_length=64)
    owner_ref = models.CharField(max_length=200)
    active = models.BooleanField(default=True)
    expires_at = models.DateTimeField(null=True, blank=True)

    def clean(self) -> None:
        super().clean()
        if self.asset_id and self.asset.site_id != self.site_id:
            raise ValidationError("media_hold_scope_invalid")
        if not re.fullmatch(r"[a-z][a-z0-9_]{2,63}", self.reason_code or ""):
            raise ValidationError("media_hold_reason_invalid")


class MediaPurgePlan(SiteOwnedModel):
    STATUSES = tuple(
        (value, value.title())
        for value in ("draft", "approved", "scheduled", "cancelled", "completed", "failed")
    )
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    asset = models.ForeignKey(MediaAsset, on_delete=models.PROTECT, related_name="purge_plans")
    requested_by = models.CharField(max_length=200)
    reason_code = models.CharField(max_length=64)
    expected_version = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    object_manifest = models.JSONField(default=list)
    reference_preview = models.JSONField(default=list)
    status = models.CharField(max_length=16, choices=STATUSES, default="draft")
    scheduled_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    result_sha256 = models.CharField(max_length=64, blank=True, default="")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["site_id", "asset", "expected_version"],
                name="sitecontent_media_purge_plan_uq",
            )
        ]

    def clean(self) -> None:
        super().clean()
        if self.asset_id and self.asset.site_id != self.site_id:
            raise ValidationError("media_purge_scope_invalid")
        if not re.fullmatch(r"[a-z][a-z0-9_]{2,63}", self.reason_code or ""):
            raise ValidationError("media_purge_reason_invalid")
        if not isinstance(self.object_manifest, list) or len(self.object_manifest) > 128:
            raise ValidationError("media_purge_manifest_invalid")
        if not isinstance(self.reference_preview, list) or len(self.reference_preview) > 128:
            raise ValidationError("media_purge_reference_preview_invalid")
        if self.status == "scheduled" and self.scheduled_at is None:
            raise ValidationError("media_purge_schedule_invalid")
        if self.status == "completed" and not self.result_sha256:
            raise ValidationError("media_purge_result_missing")


class MediaReference(SiteOwnedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    asset = models.ForeignKey(MediaAsset, on_delete=models.PROTECT, related_name="references")
    owner_type = models.SlugField(max_length=64)
    owner_id = models.UUIDField()
    content_record = models.ForeignKey(
        ContentRecord,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="media_references",
    )
    field_key = models.SlugField(max_length=100)
    owner_state = models.CharField(max_length=32)
    owner_visibility = models.CharField(
        max_length=16,
        choices=(("private", "Private"), ("authenticated", "Authenticated"), ("public", "Public")),
    )
    required = models.BooleanField(default=False)
    lock_version = models.PositiveIntegerField(default=1, validators=[MinValueValidator(1)])

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["site_id", "asset", "owner_type", "owner_id", "field_key"],
                name="sitecontent_media_reference_uq",
            )
        ]
        indexes = [
            models.Index(fields=["site_id", "asset", "owner_state"], name="media_reference_idx")
        ]

    def clean(self) -> None:
        super().clean()
        if self.asset_id and self.asset.site_id != self.site_id:
            raise ValidationError("media_reference_scope_invalid")
        if (
            self.owner_visibility == "public"
            and self.asset_id
            and self.asset.visibility != "public"
        ):
            raise ValidationError("media_reference_visibility_invalid")
        if self.required and self.asset_id and self.asset.status != MediaAsset.Status.READY:
            raise ValidationError("media_reference_not_ready")
        if self.content_record_id and (
            self.content_record.site_id != self.site_id
            or self.owner_id != self.content_record_id
            or self.owner_state != self.content_record.state
            or self.owner_type != "content-record"
        ):
            raise ValidationError("media_reference_owner_invalid")
        if self.owner_type == "content-record" and not self.content_record_id:
            raise ValidationError("media_reference_owner_invalid")


class MediaDeliveryGrant(SiteOwnedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    asset = models.ForeignKey(MediaAsset, on_delete=models.CASCADE, related_name="delivery_grants")
    object_version = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    method = models.CharField(max_length=4, choices=(("GET", "GET"), ("HEAD", "HEAD")))
    audience_ref = models.CharField(max_length=200)
    token_digest = models.CharField(max_length=64, validators=[sha256_validator])
    authorization_epoch = models.PositiveIntegerField(default=1, validators=[MinValueValidator(1)])
    expires_at = models.DateTimeField()
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["site_id", "token_digest"], name="sitecontent_media_grant_digest_uq"
            )
        ]
        indexes = [
            models.Index(fields=["site_id", "asset", "expires_at"], name="media_grant_expiry_idx")
        ]

    def clean(self) -> None:
        super().clean()
        if self.asset_id and self.asset.site_id != self.site_id:
            raise ValidationError("media_grant_scope_invalid")
        if self.expires_at <= timezone.now():
            raise ValidationError("media_grant_expiry_invalid")
        if self.revoked_at and self.revoked_at > timezone.now():
            raise ValidationError("media_grant_revocation_invalid")


class MediaExportPackage(SiteOwnedModel):
    STATUSES = tuple(
        (value, value.title()) for value in ("queued", "running", "ready", "failed", "expired")
    )
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    requested_by = models.CharField(max_length=200)
    output_format = models.CharField(
        max_length=8, choices=(("json", "JSON"), ("csv", "CSV"), ("binary", "Binary"))
    )
    projection = models.JSONField(default=list)
    status = models.CharField(max_length=16, choices=STATUSES, default="queued")
    artifact_key = models.CharField(max_length=500, blank=True, default="")
    artifact_sha256 = models.CharField(max_length=64, blank=True, default="")
    request_digest = models.CharField(max_length=64, validators=[sha256_validator])
    expires_at = models.DateTimeField()
    error_code = models.CharField(max_length=64, blank=True, default="")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["site_id", "requested_by", "request_digest"],
                name="sitecontent_media_export_replay_uq",
            )
        ]

    def clean(self) -> None:
        super().clean()
        if not isinstance(self.projection, list) or len(self.projection) > 64:
            raise ValidationError("media_export_projection_invalid")
        if self.artifact_sha256 and not re.fullmatch(SHA256_PATTERN, self.artifact_sha256):
            raise ValidationError("media_export_digest_invalid")
        if self.status == "ready" and (not self.artifact_key or not self.artifact_sha256):
            raise ValidationError("media_export_artifact_missing")
        if self.error_code and not re.fullmatch(r"media_[a-z0-9_]{3,63}", self.error_code):
            raise ValidationError("media_export_error_invalid")


class MediaAuditEvent(SiteOwnedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    sequence = models.PositiveBigIntegerField(validators=[MinValueValidator(1)])
    event_type = models.CharField(max_length=64)
    actor_ref = models.CharField(max_length=200)
    subject_ref = models.CharField(max_length=200)
    detail = models.JSONField(default=dict)
    previous_hash = models.CharField(max_length=64, validators=[sha256_validator])
    event_hash = models.CharField(max_length=64, validators=[sha256_validator])

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["site_id", "sequence"], name="sitecontent_media_audit_seq_uq"
            ),
            models.UniqueConstraint(
                fields=["site_id", "event_hash"], name="sitecontent_media_audit_hash_uq"
            ),
        ]

    def clean(self) -> None:
        super().clean()
        validate_closed_mapping(
            self.detail,
            allowed_keys={
                "code",
                "status",
                "requestId",
                "version",
                "reason",
                "method",
                "objectVersion",
                "mediaType",
                "byteSize",
                "sha256",
                "count",
            },
            error_code="media_audit_detail_invalid",
            maximum_keys=11,
        )
        if not re.fullmatch(r"media\.[a-z0-9_.-]{2,58}", self.event_type or ""):
            raise ValidationError("media_audit_type_invalid")

    def save(self, *args, **kwargs):
        if self.pk and type(self).objects.filter(pk=self.pk).exists():
            raise ValidationError("media_audit_immutable")
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("media_audit_immutable")


class MediaOutboxEvent(SiteOwnedModel):
    STATUSES = tuple(
        (value, value.title())
        for value in ("pending", "leased", "completed", "retryable", "failed")
    )
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    aggregate_ref = models.CharField(max_length=200)
    event_kind = models.CharField(max_length=64)
    idempotency_key = models.CharField(max_length=128)
    payload_digest = models.CharField(max_length=64, validators=[sha256_validator])
    status = models.CharField(max_length=16, choices=STATUSES, default="pending")
    attempt = models.PositiveSmallIntegerField(default=0)
    maximum_attempts = models.PositiveSmallIntegerField(
        default=5, validators=[MinValueValidator(1), MaxValueValidator(10)]
    )
    available_at = models.DateTimeField(default=timezone.now)
    lease_expires_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    error_code = models.CharField(max_length=64, blank=True, default="")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["site_id", "event_kind", "idempotency_key"],
                name="sitecontent_media_outbox_replay_uq",
            )
        ]
        indexes = [
            models.Index(fields=["site_id", "status", "available_at"], name="media_outbox_due_idx")
        ]

    def clean(self) -> None:
        super().clean()
        if self.attempt > self.maximum_attempts:
            raise ValidationError("media_outbox_attempt_invalid")
        if self.error_code and not re.fullmatch(r"media_[a-z0-9_]{3,63}", self.error_code):
            raise ValidationError("media_outbox_error_invalid")


class MediaEncryptionEnvelope(SiteOwnedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    object_version = models.OneToOneField(
        MediaObjectVersion, on_delete=models.PROTECT, related_name="encryption_envelope"
    )
    key_ref = models.CharField(max_length=160)
    key_version = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    wrapped_data_key_sha256 = models.CharField(max_length=64, validators=[sha256_validator])
    content_sha256 = models.CharField(max_length=64, validators=[sha256_validator])
    status = models.CharField(
        max_length=16,
        choices=(("active", "Active"), ("revoked", "Revoked")),
        default="active",
    )

    def clean(self) -> None:
        super().clean()
        if self.object_version_id and self.object_version.site_id != self.site_id:
            raise ValidationError("media_encryption_scope_invalid")
        if not re.fullmatch(r"secretref:[a-z][a-z0-9/_-]{2,127}", self.key_ref or ""):
            raise ValidationError("media_encryption_keyref_invalid")
        if self.object_version_id and self.content_sha256 != self.object_version.sha256:
            raise ValidationError("media_encryption_digest_invalid")


class MediaAbuseCase(SiteOwnedModel):
    STATUSES = tuple(
        (value, value.title())
        for value in (
            "reported",
            "quarantined",
            "dismissed",
            "appealed",
            "restored",
            "removed",
        )
    )
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    asset = models.ForeignKey(MediaAsset, on_delete=models.PROTECT, related_name="abuse_cases")
    reporter_ref = models.CharField(max_length=200)
    reviewer_ref = models.CharField(max_length=200, blank=True, default="")
    appellant_ref = models.CharField(max_length=200, blank=True, default="")
    reason_code = models.CharField(max_length=64)
    status = models.CharField(max_length=16, choices=STATUSES, default="reported")
    lock_version = models.PositiveIntegerField(default=1, validators=[MinValueValidator(1)])

    class Meta:
        indexes = [models.Index(fields=["site_id", "status", "created_at"], name="media_abuse_idx")]

    def clean(self) -> None:
        super().clean()
        if self.asset_id and self.asset.site_id != self.site_id:
            raise ValidationError("media_abuse_scope_invalid")
        if not re.fullmatch(r"media_[a-z0-9_]{3,63}", self.reason_code or ""):
            raise ValidationError("media_abuse_reason_invalid")
        actors = [
            value for value in (self.reporter_ref, self.reviewer_ref, self.appellant_ref) if value
        ]
        if len(actors) != len(set(actors)):
            raise ValidationError("media_abuse_separation_required")


class FormSubmission(SiteOwnedModel):
    class Status(models.TextChoices):
        RECEIVED = "received", "Received"
        VALIDATED = "validated", "Validated"
        QUEUED = "queued", "Queued"
        DELIVERED = "delivered", "Delivered"
        REJECTED = "rejected", "Rejected"
        EXPIRED = "expired", "Expired"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    form_key = models.SlugField(max_length=100)
    replay_key = models.CharField(max_length=128)
    request_digest = models.CharField(max_length=64, validators=[sha256_validator])
    payload = models.JSONField(default=dict)
    consent = models.JSONField(default=dict, blank=True)
    request_id = models.CharField(max_length=128, blank=True, default="")
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.RECEIVED)
    retained_until = models.DateTimeField()
    delivered_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["site_id", "form_key", "replay_key"], name="sitecontent_form_replay_uq"
            )
        ]
        indexes = [
            models.Index(
                fields=["site_id", "status", "retained_until"], name="sitecontent_form_idx"
            )
        ]

    def clean(self) -> None:
        super().clean()
        if self.retained_until <= timezone.now():
            raise ValidationError({"retained_until": "Retention expiry must be in the future."})

    @classmethod
    def expire_due(cls, *, at=None) -> int:
        at = at or timezone.now()
        with transaction.atomic():
            due = (
                cls.objects.select_for_update()
                .filter(
                    retained_until__lte=at,
                )
                .exclude(status=cls.Status.EXPIRED)
            )
            submission_ids = list(due.values_list("id", flat=True))
            if not submission_ids:
                return 0
            FormDeliveryOutbox.objects.filter(
                submission_id__in=submission_ids,
                status=FormDeliveryOutbox.Status.QUEUED,
            ).update(
                status=FormDeliveryOutbox.Status.DEAD_LETTER,
                last_error_code="retention_expired",
                updated_at=at,
            )
            return due.update(
                payload={},
                consent={},
                request_id="",
                status=cls.Status.EXPIRED,
                updated_at=at,
            )


class FormDeliveryOutbox(models.Model):
    class Status(models.TextChoices):
        QUEUED = "queued", "Queued"
        DELIVERED = "delivered", "Delivered"
        DEAD_LETTER = "dead_letter", "Dead letter"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    submission = models.OneToOneField(
        FormSubmission, on_delete=models.CASCADE, related_name="delivery"
    )
    adapter = models.SlugField(max_length=64, default="disabled")
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.QUEUED)
    attempts = models.PositiveSmallIntegerField(default=0)
    next_attempt_at = models.DateTimeField(default=timezone.now)
    last_error_code = models.CharField(max_length=64, blank=True, default="")
    delivered_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=["status", "next_attempt_at"], name="sitecontent_outbox_idx")
        ]


class SearchDocument(SiteOwnedModel):
    class Visibility(models.TextChoices):
        PUBLIC = "public", "Public"
        PRIVATE = "private", "Private"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    content = models.OneToOneField(
        ContentRecord, on_delete=models.CASCADE, related_name="search_document"
    )
    title = models.CharField(max_length=240)
    body = models.TextField()
    url_path = models.CharField(max_length=500, validators=[validate_local_path])
    visibility = models.CharField(
        max_length=16, choices=Visibility.choices, default=Visibility.PUBLIC
    )
    source_updated_at = models.DateTimeField()
    indexed_at = models.DateTimeField(auto_now_add=True)
    tombstoned_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [
            models.Index(
                fields=["site_id", "visibility", "tombstoned_at"], name="sitecontent_search_idx"
            )
        ]

    def clean(self) -> None:
        super().clean()
        if self.content_id and self.site_id != self.content.site_id:
            raise ValidationError(
                {"site_id": "Search document and content must belong to the same site."}
            )

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)


class OperationsService(SiteOwnedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    service_key = models.CharField(max_length=96, validators=[operations_identifier_validator])
    environment = models.CharField(
        max_length=16,
        choices=tuple((value, value.title()) for value in ("preview", "staging", "production")),
    )
    enabled = models.BooleanField(default=True)
    release_id = models.CharField(max_length=128, blank=True, default="")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["site_id", "environment", "service_key"],
                name="operations_service_scope_uq",
            )
        ]


class OperationsHealthSample(SiteOwnedModel):
    class State(models.TextChoices):
        HEALTHY = "healthy", "Healthy"
        DEGRADED = "degraded", "Degraded"
        UNAVAILABLE = "unavailable", "Unavailable"
        STALE = "stale", "Stale"
        UNKNOWN = "unknown", "Unknown"
        MUTED = "muted", "Muted"
        DISABLED = "disabled", "Disabled"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    service = models.ForeignKey(
        OperationsService, on_delete=models.CASCADE, related_name="health_samples"
    )
    state = models.CharField(max_length=16, choices=State.choices)
    code = models.CharField(max_length=96, validators=[operations_identifier_validator])
    latency_ms = models.PositiveIntegerField(null=True, blank=True)
    dimensions = models.JSONField(default=dict, validators=[validate_operations_dimensions])
    observed_at = models.DateTimeField()
    expires_at = models.DateTimeField()

    class Meta:
        indexes = [
            models.Index(
                fields=["site_id", "service", "-observed_at"],
                name="operations_health_recent_idx",
            )
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(expires_at__gt=models.F("observed_at")),
                name="operations_health_expiry_ck",
            )
        ]

    def clean(self) -> None:
        super().clean()
        if self.service_id and self.site_id != self.service.site_id:
            raise ValidationError("operations_health_scope_invalid")
        if self.expires_at <= self.observed_at:
            raise ValidationError("operations_health_expiry_invalid")


class OperationsSyntheticRun(SiteOwnedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    journey_key = models.CharField(max_length=96, validators=[operations_identifier_validator])
    role = models.CharField(
        max_length=16,
        choices=tuple(
            (value, value.title()) for value in ("anonymous", "member", "editor", "administrator")
        ),
    )
    source_commit = models.CharField(max_length=40)
    status = models.CharField(
        max_length=16,
        choices=tuple((value, value.title()) for value in ("running", "passed", "failed")),
    )
    result_digest = models.CharField(max_length=64, blank=True, default="")
    started_at = models.DateTimeField()
    completed_at = models.DateTimeField(null=True, blank=True)

    def clean(self) -> None:
        super().clean()
        if not re.fullmatch(r"[0-9a-f]{40}", self.source_commit or ""):
            raise ValidationError("operations_synthetic_commit_invalid")
        if self.result_digest and not re.fullmatch(SHA256_PATTERN, self.result_digest):
            raise ValidationError("operations_synthetic_digest_invalid")
        if self.status == "running" and self.completed_at is not None:
            raise ValidationError("operations_synthetic_state_invalid")
        if self.status != "running" and self.completed_at is None:
            raise ValidationError("operations_synthetic_state_invalid")


class OperationsObjective(SiteOwnedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    objective_key = models.CharField(max_length=96, validators=[operations_identifier_validator])
    indicator = models.CharField(max_length=96, validators=[operations_identifier_validator])
    target = models.DecimalField(max_digits=8, decimal_places=5)
    window_minutes = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    warning_threshold = models.DecimalField(max_digits=8, decimal_places=5)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["site_id", "objective_key"], name="operations_objective_scope_uq"
            )
        ]

    def clean(self) -> None:
        super().clean()
        if not Decimal("0") <= self.target <= Decimal("1"):
            raise ValidationError("operations_objective_target_invalid")
        if not Decimal("0") <= self.warning_threshold <= self.target:
            raise ValidationError("operations_objective_warning_invalid")


class OperationsIncident(SiteOwnedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    fingerprint = models.CharField(max_length=64, validators=[sha256_validator])
    environment = models.CharField(
        max_length=16,
        choices=tuple(
            (value, value.title()) for value in ("unknown", "preview", "staging", "production")
        ),
        default="unknown",
    )
    severity = models.CharField(
        max_length=16,
        choices=tuple((value, value.title()) for value in ("info", "warning", "high", "critical")),
    )
    state = models.CharField(
        max_length=16,
        choices=tuple(
            (value, value.replace("_", " ").title())
            for value in ("firing", "acknowledged", "resolved", "recurring")
        ),
        default="firing",
    )
    summary_code = models.CharField(max_length=96, validators=[operations_identifier_validator])
    owner_ref = models.CharField(max_length=200, blank=True, default="")
    occurrence_count = models.PositiveIntegerField(default=1, validators=[MinValueValidator(1)])
    first_observed_at = models.DateTimeField()
    last_observed_at = models.DateTimeField()
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["site_id", "environment", "fingerprint"],
                name="operations_incident_environment_scope_uq",
            ),
            models.CheckConstraint(
                condition=models.Q(last_observed_at__gte=models.F("first_observed_at")),
                name="operations_incident_time_ck",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(state="resolved", resolved_at__isnull=False)
                    | (~models.Q(state="resolved") & models.Q(resolved_at__isnull=True))
                ),
                name="operations_incident_resolution_ck",
            ),
        ]
        indexes = [
            models.Index(
                fields=["site_id", "state", "-last_observed_at"],
                name="operations_incident_idx",
            )
        ]

    def clean(self) -> None:
        super().clean()
        if self.last_observed_at < self.first_observed_at:
            raise ValidationError("operations_incident_time_invalid")
        if self.state == "resolved" and self.resolved_at is None:
            raise ValidationError("operations_incident_resolution_invalid")
        if self.state != "resolved" and self.resolved_at is not None:
            raise ValidationError("operations_incident_resolution_invalid")


class OperationsIncidentEvent(SiteOwnedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    incident = models.ForeignKey(
        OperationsIncident, on_delete=models.CASCADE, related_name="timeline"
    )
    event_key = models.CharField(max_length=96, validators=[operations_identifier_validator])
    actor_ref = models.CharField(max_length=200, blank=True, default="system")
    details = models.JSONField(default=dict, validators=[validate_operations_dimensions])
    occurred_at = models.DateTimeField()

    def clean(self) -> None:
        super().clean()
        if self.incident_id and self.site_id != self.incident.site_id:
            raise ValidationError("operations_event_scope_invalid")


class OperationsAlertDelivery(SiteOwnedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    incident = models.ForeignKey(
        OperationsIncident, on_delete=models.CASCADE, related_name="deliveries"
    )
    channel = models.CharField(max_length=32, default="discord")
    generation = models.PositiveIntegerField(default=1, validators=[MinValueValidator(1)])
    status = models.CharField(
        max_length=16,
        choices=tuple(
            (value, value.replace("_", " ").title())
            for value in ("queued", "sending", "sent", "acknowledged", "failed", "expired")
        ),
        default="queued",
    )
    attempts = models.PositiveSmallIntegerField(default=0)
    maximum_attempts = models.PositiveSmallIntegerField(default=5)
    next_attempt_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField()
    receipt_digest = models.CharField(max_length=64, blank=True, default="")
    error_code = models.CharField(max_length=96, blank=True, default="")
    claim_token = models.UUIDField(null=True, blank=True)
    claim_expires_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["site_id", "incident", "channel", "generation"],
                name="operations_delivery_replay_uq",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(
                        status="sending", claim_token__isnull=False, claim_expires_at__isnull=False
                    )
                    | (
                        ~models.Q(status="sending")
                        & models.Q(claim_token__isnull=True, claim_expires_at__isnull=True)
                    )
                ),
                name="operations_delivery_claim_ck",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        if self.incident_id and self.site_id != self.incident.site_id:
            raise ValidationError("operations_delivery_scope_invalid")
        if self.attempts > self.maximum_attempts:
            raise ValidationError("operations_delivery_attempt_invalid")
        if self.receipt_digest and not re.fullmatch(SHA256_PATTERN, self.receipt_digest):
            raise ValidationError("operations_delivery_digest_invalid")
        claimed = self.status == "sending"
        if claimed != bool(self.claim_token and self.claim_expires_at):
            raise ValidationError("operations_delivery_claim_invalid")


class TenantQuota(SiteOwnedModel):
    QUOTA_KEYS = tuple(
        (value, value.title())
        for value in ("users", "storage", "media", "api", "jobs", "email", "search", "cost")
    )
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    quota_key = models.CharField(max_length=16, choices=QUOTA_KEYS)
    limit = models.PositiveBigIntegerField()
    used = models.PositiveBigIntegerField(default=0)
    reserved = models.PositiveBigIntegerField(default=0)
    revision = models.PositiveBigIntegerField(default=1)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["site_id", "quota_key"], name="tenant_quota_scope_uq"),
            models.CheckConstraint(
                condition=models.Q(used__lte=models.F("limit")), name="tenant_quota_used_lte_limit"
            ),
            models.CheckConstraint(
                condition=models.Q(reserved__lte=models.F("limit")),
                name="tenant_quota_reserved_lte_limit",
            ),
            models.CheckConstraint(
                condition=models.Q(used__lte=models.F("limit") - models.F("reserved")),
                name="tenant_quota_total_lte_limit",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        if self.used + self.reserved > self.limit:
            raise ValidationError("tenant_quota_capacity_invalid")


class TenantQuotaReservation(SiteOwnedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    quota = models.ForeignKey(TenantQuota, on_delete=models.CASCADE, related_name="reservations")
    reservation_id = models.CharField(max_length=128, validators=[operations_identifier_validator])
    amount = models.PositiveBigIntegerField(validators=[MinValueValidator(1)])
    state = models.CharField(
        max_length=16,
        choices=tuple((value, value.title()) for value in ("reserved", "committed", "released")),
        default="reserved",
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["site_id", "reservation_id"], name="tenant_quota_reservation_scope_uq"
            )
        ]

    def clean(self) -> None:
        super().clean()
        if self.quota_id and self.site_id != self.quota.site_id:
            raise ValidationError("tenant_quota_reservation_scope_invalid")


class TenantDomainClaim(SiteOwnedModel):
    """Globally unique, tenant-owned custom-domain lifecycle state."""

    class State(models.TextChoices):
        PENDING = "pending", "Pending"
        VERIFIED = "verified", "Verified"
        ACTIVE = "active", "Active"
        REVOKED = "revoked", "Revoked"
        EXPIRED = "expired", "Expired"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    domain = models.CharField(max_length=253, unique=True)
    challenge_digest = models.CharField(max_length=64, validators=[sha256_validator])
    evidence_digest = models.CharField(max_length=64, blank=True, default="")
    approval_digest = models.CharField(max_length=64, blank=True, default="")
    release_id = models.CharField(max_length=128, blank=True, default="")
    state = models.CharField(max_length=16, choices=State.choices, default=State.PENDING)
    canonical = models.BooleanField(default=False)
    expires_at = models.DateTimeField()
    verified_at = models.DateTimeField(null=True, blank=True)
    revision = models.PositiveBigIntegerField(default=1)

    class Meta:
        indexes = [
            models.Index(fields=["site_id", "state", "domain"], name="tenant_domain_state_idx")
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["site_id"],
                condition=models.Q(canonical=True, state="active"),
                name="tenant_one_active_canonical_uq",
            ),
            models.CheckConstraint(
                condition=models.Q(canonical=False) | models.Q(state="active"),
                name="tenant_domain_canonical_state_ck",
            ),
            models.CheckConstraint(
                condition=(
                    ~models.Q(state__in=("verified", "active"))
                    | (models.Q(verified_at__isnull=False) & ~models.Q(evidence_digest=""))
                ),
                name="tenant_domain_verification_ck",
            ),
            models.CheckConstraint(
                condition=(
                    ~models.Q(state="active")
                    | (~models.Q(approval_digest="") & ~models.Q(release_id=""))
                ),
                name="tenant_domain_activation_ck",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        normalized = self.domain.strip().lower().rstrip(".")
        domain_pattern = re.compile(
            r"^(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$"
        )
        if "*" in normalized or not domain_pattern.fullmatch(normalized):
            raise ValidationError("tenant_domain_invalid")
        if normalized.startswith("xn--") or ".xn--" in normalized:
            raise ValidationError("tenant_domain_homograph_forbidden")
        self.domain = normalized
        for field in ("evidence_digest", "approval_digest"):
            value = getattr(self, field)
            if value and not re.fullmatch(SHA256_PATTERN, value):
                raise ValidationError(f"tenant_domain_{field}_invalid")
        if self.expires_at.tzinfo is None:
            raise ValidationError("tenant_domain_expiry_invalid")
        if self.state in {self.State.VERIFIED, self.State.ACTIVE} and not (
            self.verified_at and self.evidence_digest
        ):
            raise ValidationError("tenant_domain_verification_required")
        if self.state == self.State.ACTIVE and not (self.approval_digest and self.release_id):
            raise ValidationError("tenant_domain_activation_binding_required")
        if self.canonical and self.state != self.State.ACTIVE:
            raise ValidationError("tenant_domain_canonical_state_invalid")


class DestructiveApprovalUse(SiteOwnedModel):
    """Durable one-time ledger for destructive approval nonces."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    nonce = models.CharField(max_length=128)
    approval_digest = models.CharField(max_length=64, validators=[sha256_validator])
    expires_at = models.DateTimeField()
    consumed_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["site_id", "nonce"], name="destructive_approval_nonce_uq"
            ),
            models.CheckConstraint(
                condition=models.Q(expires_at__gt=models.F("consumed_at")),
                name="destructive_approval_lifetime_ck",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{15,127}", self.nonce or ""):
            raise ValidationError("destructive_approval_nonce_invalid")
        if self.expires_at.tzinfo is None or self.consumed_at.tzinfo is None:
            raise ValidationError("destructive_approval_time_invalid")


class TenantLifecycleState(SiteOwnedModel):
    """One durable, revisioned lifecycle record for each tenant."""

    STATES = tuple(
        (value, value.replace("_", " ").title())
        for value in (
            "provisioning",
            "active",
            "suspended",
            "archived",
            "restoring",
            "deleting",
            "deleted",
        )
    )
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    state = models.CharField(max_length=16, choices=STATES, default="provisioning")
    owner_ref = models.CharField(max_length=200)
    configuration = models.JSONField(default=dict, validators=[validate_operations_dimensions])
    revision = models.PositiveBigIntegerField(default=1, validators=[MinValueValidator(1)])
    last_operation_id = models.UUIDField(default=uuid.uuid4)
    last_receipt_digest = models.CharField(max_length=64, validators=[sha256_validator])

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["site_id"], name="tenant_lifecycle_site_uq")
        ]
        indexes = [models.Index(fields=["state", "updated_at"], name="tenant_lifecycle_state_idx")]


class TenantLifecycleEvent(SiteOwnedModel):
    """Immutable tenant-private lifecycle and ownership history."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    operation_id = models.UUIDField()
    operation = models.CharField(max_length=32, validators=[operations_identifier_validator])
    from_state = models.CharField(max_length=16)
    to_state = models.CharField(max_length=16)
    actor_ref = models.CharField(max_length=200)
    target_owner_ref = models.CharField(max_length=200, blank=True, default="")
    revision = models.PositiveBigIntegerField(validators=[MinValueValidator(1)])
    receipt_digest = models.CharField(max_length=64, validators=[sha256_validator])

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["site_id", "operation_id"], name="tenant_lifecycle_operation_uq"
            )
        ]
        indexes = [
            models.Index(fields=["site_id", "created_at"], name="tenant_lifecycle_event_idx")
        ]


class DurableJob(SiteOwnedModel):
    """Canonical tenant job envelope; payload values live in protected storage."""

    STATES = tuple(
        (value, value.replace("_", " ").title())
        for value in ("queued", "leased", "succeeded", "retry", "dead_letter", "cancelled")
    )
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner_ref = models.CharField(max_length=200)
    generation = models.PositiveIntegerField(default=1, validators=[MinValueValidator(1)])
    job_type = models.CharField(max_length=96, validators=[operations_identifier_validator])
    payload_digest = models.CharField(max_length=64, validators=[sha256_validator])
    payload_schema = models.PositiveIntegerField(default=1, validators=[MinValueValidator(1)])
    idempotency_key = models.CharField(max_length=128, validators=[operations_identifier_validator])
    state = models.CharField(max_length=16, choices=STATES, default="queued")
    attempts = models.PositiveSmallIntegerField(default=0)
    maximum_attempts = models.PositiveSmallIntegerField(default=5)
    available_at = models.DateTimeField(default=timezone.now)
    lease_owner = models.CharField(max_length=200, blank=True, default="")
    lease_token = models.UUIDField(null=True, blank=True)
    lease_expires_at = models.DateTimeField(null=True, blank=True)
    result_digest = models.CharField(max_length=64, blank=True, default="")
    error_code = models.CharField(max_length=96, blank=True, default="")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["site_id", "idempotency_key"], name="durable_job_replay_uq"
            ),
            models.CheckConstraint(
                condition=models.Q(attempts__lte=models.F("maximum_attempts")),
                name="durable_job_attempts_lte_max",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(
                        state="leased",
                        lease_token__isnull=False,
                        lease_expires_at__isnull=False,
                    )
                    & ~models.Q(lease_owner="")
                    | (
                        ~models.Q(state="leased")
                        & models.Q(lease_owner="")
                        & models.Q(lease_token__isnull=True)
                        & models.Q(lease_expires_at__isnull=True)
                    )
                ),
                name="durable_job_lease_ck",
            ),
            models.CheckConstraint(
                condition=models.Q(payload_digest__regex=r"^[0-9a-f]{64}$"),
                name="durable_job_payload_digest_ck",
            ),
            models.CheckConstraint(
                condition=models.Q(result_digest="")
                | models.Q(result_digest__regex=r"^[0-9a-f]{64}$"),
                name="durable_job_result_digest_ck",
            ),
            models.CheckConstraint(
                condition=models.Q(job_type__regex=r"^[a-z][a-z0-9_.:-]{2,95}$")
                & models.Q(idempotency_key__regex=r"^[a-z][a-z0-9_.:-]{2,127}$")
                & models.Q(owner_ref__regex=r"^[a-z][a-z0-9_.:-]{2,127}$"),
                name="durable_job_identity_ck",
            ),
        ]
        indexes = [
            models.Index(fields=["site_id", "state", "available_at"], name="durable_job_ready_idx")
        ]

    def clean(self) -> None:
        super().clean()
        leased = self.state == "leased"
        if leased != bool(self.lease_owner and self.lease_token and self.lease_expires_at):
            raise ValidationError("durable_job_lease_invalid")
        if self.result_digest and not re.fullmatch(SHA256_PATTERN, self.result_digest):
            raise ValidationError("durable_job_result_invalid")


class DurableSchedule(SiteOwnedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    schedule_key = models.CharField(max_length=96, validators=[operations_identifier_validator])
    job_type = models.CharField(max_length=96, validators=[operations_identifier_validator])
    timezone = models.CharField(max_length=255, default="UTC")
    rule = models.CharField(max_length=128)
    missed_policy = models.CharField(
        max_length=16, choices=(("skip", "Skip"), ("once", "Once")), default="once"
    )
    overlap_policy = models.CharField(
        max_length=16, choices=(("forbid", "Forbid"), ("replace", "Replace")), default="forbid"
    )
    next_run_at = models.DateTimeField()
    last_run_at = models.DateTimeField(null=True, blank=True)
    enabled = models.BooleanField(default=True)
    revision = models.PositiveBigIntegerField(default=1)
    claim_token = models.UUIDField(null=True, blank=True)
    claim_expires_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["site_id", "schedule_key"], name="durable_schedule_scope_uq"
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(claim_token__isnull=True, claim_expires_at__isnull=True)
                    | models.Q(claim_token__isnull=False, claim_expires_at__isnull=False)
                ),
                name="durable_schedule_claim_ck",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        try:
            ZoneInfo(self.timezone)
        except ZoneInfoNotFoundError as exc:
            raise ValidationError("durable_schedule_timezone_invalid") from exc


class BreakGlassGrant(SiteOwnedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    requester_ref = models.CharField(max_length=200)
    approver_ref = models.CharField(max_length=200)
    scope = models.CharField(max_length=96, validators=[operations_identifier_validator])
    reason_digest = models.CharField(max_length=64, validators=[sha256_validator])
    approval_digest = models.CharField(max_length=64, validators=[sha256_validator])
    expires_at = models.DateTimeField()
    revoked_at = models.DateTimeField(null=True, blank=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=~models.Q(requester_ref=models.F("approver_ref")),
                name="break_glass_independent_approver_ck",
            )
        ]

    def clean(self) -> None:
        super().clean()
        if self.requester_ref == self.approver_ref:
            raise ValidationError("break_glass_independent_approval_required")
        if self.expires_at.tzinfo is None:
            raise ValidationError("break_glass_expiry_invalid")


class TenantNotification(SiteOwnedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner_ref = models.CharField(max_length=200)
    event_key = models.CharField(max_length=96, validators=[operations_identifier_validator])
    family = models.CharField(
        max_length=16,
        choices=tuple((value, value.title()) for value in ("security", "transactional", "product")),
    )
    channel = models.CharField(
        max_length=16, choices=tuple((value, value.title()) for value in ("in_app", "email"))
    )
    content_digest = models.CharField(max_length=64, validators=[sha256_validator])
    idempotency_key = models.CharField(max_length=128, validators=[operations_identifier_validator])
    state = models.CharField(
        max_length=16,
        choices=tuple(
            (value, value.title())
            for value in ("queued", "sent", "bounced", "complained", "suppressed", "failed")
        ),
        default="queued",
    )
    available_at = models.DateTimeField(default=timezone.now)
    delivered_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["site_id", "idempotency_key", "channel"],
                name="tenant_notification_replay_uq",
            )
        ]


class WorkspacePolicyQuerySet(models.QuerySet):
    def for_tenant(self, tenant_id: str):
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", str(tenant_id or "")):
            raise ValidationError("tenant_invalid")
        return self.filter(site_id=tenant_id)


class WorkspacePolicy(CanonicalWorkspacePolicy):
    objects = WorkspacePolicyQuerySet.as_manager()

    class Meta(CanonicalWorkspacePolicy.Meta):
        abstract = False


class ReviewRecordScope:
    def clean(self):
        super().clean()
        if self.record_id and self.record.site_id != self.site_id:
            raise ValidationError("review_record_scope_invalid")


class ReviewSubject(ReviewRecordScope, CanonicalReviewSubject):
    record = models.OneToOneField(
        ContentRecord, on_delete=models.CASCADE, related_name="review_subject"
    )
    objects = WorkspacePolicyQuerySet.as_manager()

    class Meta(CanonicalReviewSubject.Meta):
        abstract = False


class ReviewApprovalQuerySet(WorkspacePolicyQuerySet):
    def update(self, **kwargs):
        raise ValidationError("review_approval_append_only")

    def delete(self):
        raise ValidationError("review_approval_append_only")


class ReviewApproval(ReviewRecordScope, CanonicalReviewApproval):
    record = models.ForeignKey(
        ContentRecord, on_delete=models.CASCADE, related_name="review_approvals"
    )
    objects = ReviewApprovalQuerySet.as_manager()

    class Meta(CanonicalReviewApproval.Meta):
        abstract = False
        constraints = [
            *CanonicalReviewApproval.Meta.constraints,
            models.UniqueConstraint(
                fields=("site_id", "record", "subject_revision", "policy_version", "reviewer_id"),
                name="sitecontent_review_approval_uq",
            ),
        ]

    def save(self, *args, **kwargs):
        if not self._state.adding or kwargs.get("force_update") or kwargs.get("update_fields"):
            raise ValidationError("review_approval_append_only")
        # A reconstructed instance with an existing UUID must not fall through
        # Django's UPDATE-before-INSERT behavior and rewrite immutable evidence.
        kwargs["force_insert"] = True
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("review_approval_append_only")


class ReviewDigestBatch(CanonicalReviewDigestBatch):
    objects = WorkspacePolicyQuerySet.as_manager()

    class Meta(CanonicalReviewDigestBatch.Meta):
        abstract = False


class ReviewNotificationIntent(ReviewRecordScope, CanonicalReviewNotificationIntent):
    record = models.ForeignKey(
        ContentRecord, on_delete=models.CASCADE, related_name="review_notification_intents"
    )
    digest_batch = models.ForeignKey(
        ReviewDigestBatch, on_delete=models.PROTECT, null=True, blank=True, related_name="intents"
    )
    objects = WorkspacePolicyQuerySet.as_manager()

    class Meta(CanonicalReviewNotificationIntent.Meta):
        abstract = False
        indexes = [
            models.Index(fields=("site_id", "status", "available_at"), name="review_intent_due_idx")
        ]

    def clean(self):
        super().clean()
        if self.digest_batch_id and (
            self.digest_batch.site_id != self.site_id
            or self.digest_batch.recipient_id != self.recipient_id
        ):
            raise ValidationError("review_digest_scope_invalid")


class ReviewNotificationDelivery(CanonicalReviewNotificationDelivery):
    intent = models.OneToOneField(
        ReviewNotificationIntent,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="delivery",
    )
    digest_batch = models.OneToOneField(
        ReviewDigestBatch, on_delete=models.PROTECT, null=True, blank=True, related_name="delivery"
    )
    objects = WorkspacePolicyQuerySet.as_manager()

    class Meta(CanonicalReviewNotificationDelivery.Meta):
        abstract = False
        constraints = [
            *CanonicalReviewNotificationDelivery.Meta.constraints,
            models.CheckConstraint(
                condition=(
                    models.Q(intent__isnull=False, digest_batch__isnull=True)
                    | models.Q(intent__isnull=True, digest_batch__isnull=False)
                ),
                name="sitecontent_delivery_source_ck",
            ),
        ]

    def clean(self):
        super().clean()
        if bool(self.intent_id) == bool(self.digest_batch_id):
            raise ValidationError("review_delivery_source_invalid")
        source = self.intent if self.intent_id else self.digest_batch
        if source.site_id != self.site_id or source.recipient_id != self.recipient_id:
            raise ValidationError("review_delivery_scope_invalid")


class OwnerSiteHealthObservation(models.Model):
    """Only the latest redacted internal-link receipt for each opted-in site."""

    site_id = models.CharField(primary_key=True, max_length=63, validators=[site_id_validator])
    observed_at = models.DateTimeField()
    status = models.CharField(
        max_length=8,
        choices=[(s, s.title()) for s in ("unknown", "healthy", "failed", "partial")],
    )
    failure_count = models.PositiveIntegerField()
    affected_routes = models.JSONField(default=list)
    release_generation = models.PositiveBigIntegerField(null=True)
    release_manifest_digest = models.CharField(max_length=64, null=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(status__in=("unknown", "healthy", "failed", "partial"))
                & models.Q(failure_count__lte=10_000),
                name="owner_health_receipt_bounds",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(release_generation__isnull=True, release_manifest_digest__isnull=True)
                    | (
                        models.Q(release_generation__isnull=False, release_generation__gt=0)
                        & models.Q(
                            release_manifest_digest__isnull=False,
                            release_manifest_digest__regex=r"^[0-9a-f]{64}$",
                        )
                    )
                ),
                name="owner_health_release_binding",
            ),
        ]


class SiteSeoDraft(SiteOwnedModel):
    """Owner-editable SEO draft, separate from immutable release artifacts."""

    site_id = models.CharField(max_length=63, primary_key=True, validators=[site_id_validator])
    enabled = models.BooleanField(default=False)
    version = models.UUIDField(default=uuid.uuid4, editable=False)
    # Trusted per-site inventory; API role cannot change these columns.
    route_catalog = models.JSONField(default=list)
    approved_share_image_paths = models.JSONField(default=list)
    reserved_paths = models.JSONField(default=list)
    metadata = models.JSONField(default=dict)
    redirects = models.JSONField(default=dict)
