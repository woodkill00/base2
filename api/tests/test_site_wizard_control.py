from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from api.services.site_wizard_control import WizardRequest, make_attempt, replay_matches


def payload(**kwargs):
    return {"requestId": str(uuid4()), "name": "Atlas Studio", "description": "A local portfolio.",
            "theme": "obsidian", "modules": ["gallery", "forms"], **kwargs}


def test_runner_payload_is_closed_and_has_distinct_server_owned_identity():
    one = WizardRequest.model_validate(payload())
    actor = uuid4()
    pinned = "a" * 40
    first = make_attempt(one, site_id="test-site", actor=actor, source_commit=pinned)
    other = make_attempt(one, site_id="test-site", actor=actor, source_commit=pinned)
    assert first.id != other.id and first.profile_id != other.profile_id
    assert first.profile_id == f"pilot-{first.id.hex}"
    assert first.actor == actor and first.source_commit == pinned
    assert first.runner_input == {
        "attempt_id": str(first.id), "profile_id": first.profile_id,
        "name": one.name, "description": one.description,
        "theme": one.theme, "modules": ["forms", "gallery"],
    }
    assert UUID(first.runner_input["attempt_id"]) == first.id


@pytest.mark.parametrize("mutation", [
    {"outputPath": "/tmp/not-owned"}, {"source_commit": "a" * 40},
    {"module": "gallery"}, {"theme": "custom"}, {"modules": ["gallery", "gallery"]},
    {"modules": ["payments"]}, {"modules": ["gallery"]}, {"name": "   "},
    {"name": "Line\nBreak"}, {"description": "Short"},
])
def test_request_rejects_unscoped_input(mutation):
    with pytest.raises(ValidationError):
        WizardRequest.model_validate(payload(**mutation))


def test_idempotency_is_stable_for_selected_modules_and_rejects_changed_brand_or_source():
    raw = payload()
    a = WizardRequest.model_validate(raw)
    b = WizardRequest.model_validate({**raw, "modules": ["forms", "gallery"]})
    other = WizardRequest.model_validate({**raw, "name": "Other Studio"})
    attempt = make_attempt(a, site_id="test-site", actor=uuid4(), source_commit="a" * 40)
    assert replay_matches(attempt.request_digest, b, "a" * 40)
    assert not replay_matches(attempt.request_digest, other, "a" * 40)
    assert not replay_matches(attempt.request_digest, b, "b" * 40)


def test_invalid_internal_source_is_rejected():
    with pytest.raises(ValueError, match="wizard_source_unavailable"):
        make_attempt(WizardRequest.model_validate(payload()), site_id="test-site",
                     actor=uuid4(), source_commit="main")
