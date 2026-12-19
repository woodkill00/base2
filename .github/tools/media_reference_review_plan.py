"""Build an unsigned Media reference proposal, never an approval or baseline write.

Use only reports and authorizations independently verified by release tooling.
Result is for visual review; publishing it does not admit a reference.
"""
from __future__ import annotations

from hashlib import sha256
import json
import re

from required_visual_failure_details import MEDIA_PATH
from visual_evidence_summary import binding_valid

HEX = re.compile(r"[0-9a-f]{64}")
GIT = re.compile(r"[0-9a-f]{40}")
LABEL = re.compile(r"overview|[0-9]{3}")
DRIFT = {"dependencyHash", "environmentHash"}
SINGLE_APPROVED_SCOPE = ("chromium-landscape-touch", "media-library", "003")


def json_sha(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                             ensure_ascii=True, allow_nan=False).encode("ascii")).hexdigest()


def require(condition, code):
    if not condition:
        raise ValueError(code)


def make_proposal(*, identity, evidence_identity, pixel_identity, original_bytes, native,
                  pixel_frames, approved_change=None):
    """Check one scope against exact native and separately verified pixel evidence."""
    fields = {"sourceCommit", "sourceTree", "runId", "attempt"}
    require(set(identity) == fields and evidence_identity == identity and pixel_identity == identity,
            "media_proposal_wrong_run_or_source")
    require(all(isinstance(identity[key], str) and GIT.fullmatch(identity[key])
                for key in ("sourceCommit", "sourceTree"))
            and all(isinstance(identity[key], str) and re.fullmatch(r"[1-9][0-9]{0,19}", identity[key])
                    for key in ("runId", "attempt")), "media_proposal_invalid_identity")
    require(0 < len(original_bytes) <= 512 * 1024, "media_proposal_manifest_size")
    ref = native.get("reference")
    parsed = MEDIA_PATH.fullmatch(ref) if isinstance(ref, str) else None
    require(parsed and sha256(original_bytes).hexdigest() == native.get("referenceManifestSha256"),
            "media_proposal_original_manifest_mismatch")
    old = json.loads(original_bytes)
    binding = old.get("binding")
    require(old.get("schemaVersion") == 1 and binding_valid(binding), "media_proposal_invalid_original")
    state, prior_alt, project = parsed.groups()
    require((state, project) == (binding["state"], binding["project"])
            == (native.get("caseId"), native.get("project"))
            and (not prior_alt or prior_alt == binding["environmentHash"]), "media_proposal_wrong_scope")
    changes = native.get("differingFields")
    require(isinstance(changes, list) and changes == sorted(set(changes)) and set(changes) <= DRIFT,
            "media_proposal_non_fingerprint_difference")
    new = dict(binding)
    for key in sorted(DRIFT):
        value = native.get(key)
        require(isinstance(value, str) and HEX.fullmatch(value), "media_proposal_invalid_fingerprint")
        new[key] = value
    require(changes == sorted(k for k in DRIFT if binding[k] != new[k])
            and native.get("actualBindingSha256") == json_sha(new)
            and native.get("scheduleSha256") == json_sha(new["schedule"]),
            "media_proposal_binding_does_not_reconstruct")
    old_images = old.get("images")
    require(isinstance(old_images, list) and 1 <= len(old_images) <= 64
            and isinstance(native.get("frames"), list) and isinstance(pixel_frames, list)
            and len(native["frames"]) == len(pixel_frames) == len(old_images),
            "media_proposal_frame_inventory")
    expected = {}
    for entry in old_images:
        name, digest = entry["name"], entry["sha256"]
        prefix = f"sequence-{state}-"
        require(name.startswith(prefix) and name.endswith(".png") and HEX.fullmatch(digest),
                "media_proposal_frame_identity")
        label = name[len(prefix):-4]
        require(LABEL.fullmatch(label) and label not in expected, "media_proposal_frame_identity")
        expected[label] = digest
    native_by = {frame["label"]: frame for frame in native["frames"]}
    pixels_by = {frame["label"]: frame for frame in pixel_frames}
    require(set(native_by) == set(pixels_by) == set(expected)
            and len(native_by) == len(pixels_by) == len(old_images), "media_proposal_frame_inventory")
    target = {}
    for label, old_sha in expected.items():
        check = pixels_by[label]
        captured = native_by[label].get("actualSha256")
        require(isinstance(captured, str) and HEX.fullmatch(captured)
                and check.get("passed") is True and check.get("actualSha256") == captured,
                "media_proposal_pixel_or_capture_failed")
        ref_sha = check.get("referenceSha256")
        if ref_sha != old_sha:
            require((project, state, label) == SINGLE_APPROVED_SCOPE
                    and approved_change == {
                        "project": project, "state": state, "label": label,
                        "beforeSha256": old_sha, "afterSha256": ref_sha,
                    }
                    and isinstance(ref_sha, str) and HEX.fullmatch(ref_sha),
                    "media_proposal_frame_change_unapproved")
        target[label] = ref_sha
    if approved_change is not None:
        require((project, state) == SINGLE_APPROVED_SCOPE[:2]
                and target.get("003") == approved_change["afterSha256"]
                and target.get("003") != expected.get("003"), "media_proposal_unused_frame_approval")
    images = [{"name": entry["name"], "sha256": target[entry["name"][len(f"sequence-{state}-"):-4]]}
              for entry in old_images]
    return {
        "kind": "unsigned-media-reference-proposal", "approvalRequired": True,
        "candidateSource": dict(identity), "priorManifestSha256": native["referenceManifestSha256"],
        "project": project, "state": state, "binding": new, "images": images,
        "bindingSha256": json_sha(new), "imagesSha256": json_sha(images),
        "changedFrames": [label for label in expected if expected[label] != target[label]],
    }
