"""Closed control-plane contract for a local, committed-source site pilot."""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from hmac import compare_digest
import json
import re
from typing import Any, Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator


Theme = Literal["obsidian", "volcanic"]
PublicModule = Literal["forms", "gallery"]
SOURCE = re.compile(r"[a-f0-9]{40}")


class WizardRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_id: UUID = Field(alias="requestId")
    name: str = Field(min_length=3, max_length=120)
    description: str = Field(min_length=10, max_length=500)
    theme: Theme
    modules: list[PublicModule] = Field(max_length=2)

    @field_validator("name", "description", mode="before")
    @classmethod
    def normalize_label(cls, value: Any) -> Any:
        if not isinstance(value, str) or any(ord(char) < 32 or ord(char) == 127 for char in value):
            raise ValueError("wizard_label_invalid")
        return value.strip()

    @field_validator("modules")
    @classmethod
    def use_pilot_modules(cls, value: list[PublicModule]) -> list[PublicModule]:
        if len(value) != 2 or set(value) != {"gallery", "forms"}:
            raise ValueError("wizard_pilot_needs_gallery_and_contact")
        return ["forms", "gallery"]


@dataclass(frozen=True)
class AttemptIntent:
    id: UUID
    site_id: str
    actor: UUID
    request_id: UUID
    profile_id: str
    source_commit: str
    request_digest: str
    runner_input: dict[str, object]


def _digest(request: WizardRequest, source_commit: str) -> str:
    if not SOURCE.fullmatch(source_commit):
        raise ValueError("wizard_source_unavailable")
    configuration = request.model_dump(mode="json", exclude={"request_id"})
    encoded = json.dumps({"source_commit": source_commit, "wizard_request": configuration},
                         sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return sha256(encoded.encode("utf-8")).hexdigest()


def make_attempt(request: WizardRequest, *, site_id: str, actor: UUID,
                 source_commit: str) -> AttemptIntent:
    digest = _digest(request, source_commit)
    identity = uuid4()
    profile_id = f"pilot-{identity.hex}"
    return AttemptIntent(
        id=identity, site_id=site_id, actor=actor, request_id=request.request_id,
        profile_id=profile_id, source_commit=source_commit, request_digest=digest,
        runner_input={
            "attempt_id": str(identity), "profile_id": profile_id,
            **request.model_dump(mode="json", exclude={"request_id"}),
        },
    )


def replay_matches(saved_digest: str, request: WizardRequest, source_commit: str) -> bool:
    return compare_digest(saved_digest, _digest(request, source_commit))
