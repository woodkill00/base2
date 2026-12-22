"""Bind the exceptional Media reference changes to a protected review receipt.

The protected workflow is responsible for obtaining the GitHub decision and
sealing its exact bundle. This verifier never grants authorization or writes
approval records. In its absence, retain the legacy reviewed-surface guard.
"""
from __future__ import annotations

import hashlib
import json
import re
import stat
import subprocess
from pathlib import Path

from scripts.python.media_reference_paths import APPROVED_003, LEGACY_003, LOGICAL_003, PROJECT, STATE, expected_media_frame_name

TRUSTED_RECEIPT = Path("/var/lib/base2-media-approval/receipt.json")
SNAPSHOTS = Path("react-app/e2e/media/media-release.spec.ts-snapshots")
FIXTURE = "react-app/e2e/media/media-release.spec.ts"
HEX64 = re.compile(r"[a-f0-9]{64}")
HEX40 = re.compile(r"[a-f0-9]{40}")


def need(condition, error):
    if not condition:
        raise ValueError(error)


def canonical_sha(row):
    return hashlib.sha256(json.dumps(row, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=True, allow_nan=False).encode()).hexdigest()



PROFILE = re.compile(r"[a-z0-9][a-z0-9._+-]{0,127}")
SEAL_KEYS = {"authorization", "bundleText"}
ENVELOPE_KEYS = {"schemaVersion", "activeProfile", "reviews"}
SEAL_MAX_BYTES = 1024 * 1024
ENVELOPE_MAX_PROFILES = 4
ENVELOPE_MAX_BYTES = ENVELOPE_MAX_PROFILES * SEAL_MAX_BYTES + 4096


def strict_pairs(pairs):
    result = dict(pairs)
    need(len(result) == len(pairs), "media-review-receipt-duplicate-key")
    return result


def review_seals(receipt: dict) -> list[dict]:
    """Validate the protected envelope, not the choice made by the browser."""
    need(isinstance(receipt, dict), "media-review-receipt-shape")
    if set(receipt) == SEAL_KEYS:
        return [receipt]
    need(set(receipt) == ENVELOPE_KEYS
         and type(receipt["schemaVersion"]) is int and receipt["schemaVersion"] == 2,
         "media-review-receipt-shape")
    active, rows = receipt["activeProfile"], receipt["reviews"]
    need(isinstance(active, str) and PROFILE.fullmatch(active)
         and isinstance(rows, list) and 2 <= len(rows) <= ENVELOPE_MAX_PROFILES,
         "media-review-profile-inventory")
    profiles = set()
    seals = []
    for row in rows:
        need(isinstance(row, dict) and set(row) == {"profile", "seal"}
             and isinstance(row["profile"], str) and PROFILE.fullmatch(row["profile"])
             and isinstance(row["seal"], dict) and set(row["seal"]) == SEAL_KEYS,
             "media-review-profile-shape")
        need(row["profile"] not in profiles, "media-review-duplicate-profile")
        profiles.add(row["profile"])
        seals.append(row["seal"])
    need(active in profiles, "media-review-active-profile-missing")
    return seals


def reviewed_profile_files(root: Path, receipt: dict) -> set[str]:
    """Union independently validated static paths; never select a runtime reference."""
    seals = review_seals(receipt)
    if len(seals) == 1:
        return reviewed_files(root, seals[0])
    used_paths = set()
    common_source = None
    approvals, heads, captures, bundles = set(), set(), set(), set()
    for seal in seals:
        identity, _ = review_identity(seal)
        auth = seal["authorization"]
        source = (identity["sourceCommit"], identity["sourceTree"])
        need(common_source is None or source == common_source, "media-review-cross-profile-source")
        common_source = source
        approval, head, bundle = auth["approvalRunId"], auth["approvalHeadSha"], auth["bundleSha256"]
        capture = (identity["runId"], identity["attempt"])
        need(approval not in approvals and head not in heads
             and capture not in captures and bundle not in bundles,
             "media-review-duplicate-profile-evidence")
        approvals.add(approval)
        heads.add(head)
        captures.add(capture)
        bundles.add(bundle)
        paths = reviewed_files(root, seal)
        need(FIXTURE in paths and not ((paths & used_paths) - {FIXTURE}),
             "media-review-cross-profile-path-collision")
        used_paths.update(paths)
    return used_paths


def protected_receipt():
    if not TRUSTED_RECEIPT.exists() and not TRUSTED_RECEIPT.is_symlink():
        return None
    for path in (*reversed(TRUSTED_RECEIPT.parents), TRUSTED_RECEIPT):
        st = path.lstat()
        expected_type = stat.S_ISREG if path == TRUSTED_RECEIPT else stat.S_ISDIR
        need(expected_type(st.st_mode) and st.st_uid == 0 and not st.st_mode & 0o022,
             "media-review-receipt-untrusted")
    size = TRUSTED_RECEIPT.stat().st_size
    need(0 < size <= ENVELOPE_MAX_BYTES, "media-review-receipt-size")
    data = json.loads(TRUSTED_RECEIPT.read_bytes(), object_pairs_hook=strict_pairs)
    if isinstance(data, dict) and set(data) == SEAL_KEYS:
        need(size <= SEAL_MAX_BYTES, "media-review-receipt-size")
    review_seals(data)
    return data


def review_identity(seal: dict):
    auth = seal["authorization"]
    need(isinstance(auth, dict) and isinstance(seal["bundleText"], str),
         "media-review-receipt-shape")
    raw = seal["bundleText"].encode("utf-8")
    need(0 < len(raw) <= SEAL_MAX_BYTES, "media-review-receipt-size")
    need(auth.get("purpose") == "media-reference-metadata-only"
         and auth.get("reviewerId") == 43331523 and auth.get("approvalEnvironmentId") == 30904031875
         and auth.get("approvalAttempt") == 1
         and type(auth.get("approvalRunId")) is int and auth["approvalRunId"] > 0
         and HEX40.fullmatch(auth["approvalHeadSha"])
         and hashlib.sha256(raw).hexdigest() == auth.get("bundleSha256"),
         "media-review-authority-mismatch")
    bundle = json.loads(raw, object_pairs_hook=strict_pairs)
    identity = bundle["source"]
    need(identity == dict(sourceCommit=auth["candidateCommit"], sourceTree=auth["candidateTree"],
                          runId=str(auth["evidenceRunId"]), attempt=str(auth["evidenceAttempt"]))
         and HEX40.fullmatch(identity["sourceCommit"]) and HEX40.fullmatch(identity["sourceTree"])
         and bundle.get("kind") == "unsigned-media-review-bundle"
         and bundle.get("approvalRequired") is True, "media-review-source-or-scope")
    return identity, bundle


def reviewed_files(root: Path, seal: dict) -> set[str]:
    identity, bundle = review_identity(seal)
    git = lambda *args: subprocess.check_output(["git", *args], cwd=root, timeout=20)
    src, tree = identity["sourceCommit"], identity["sourceTree"]
    need(git("rev-parse", f"{src}^{{tree}}").decode().strip() == tree, "media-review-tree-mismatch")
    # This also ensures an out-of-tree diagnostic cannot authorize the release.
    git("merge-base", "--is-ancestor", src, "HEAD")
    need(git("show", f"{src}:{FIXTURE}") == (root / FIXTURE).read_bytes(), "media-review-fixture-changed")
    records = bundle["records"]
    need(bundle["scopeCount"] == len(records) == 35 and bundle["frameCount"] == 141,
         "media-review-incomplete-coverage")
    allowed = {FIXTURE}
    native_scopes = set()
    frame_count = 0
    changes = 0
    for row in records:
        binding, images = row["binding"], row["images"]
        project, state, env = binding["project"], binding["state"], binding["environmentHash"]
        need(re.fullmatch(r"[a-z0-9-]{1,60}", project) and
             re.fullmatch(r"media-(?:detail-(?:ready|pending|deleted|restored)|picker|library)", state) and
             HEX64.fullmatch(env), "media-review-invalid-scope")
        need((project, state) not in native_scopes and row["candidateSource"] == identity
             and row["bindingSha256"] == canonical_sha(binding)
             and row["imagesSha256"] == canonical_sha(images), "media-review-unbound-record")
        native_scopes.add((project, state))
        original_name = SNAPSHOTS / f"sequence-{state}-{project}-linux.json"
        original = git("show", f"{src}:{original_name.as_posix()}")
        need(hashlib.sha256(original).hexdigest() == row["priorManifestSha256"],
             "media-review-prior-manifest-mismatch")
        prior = json.loads(original)
        need(set(binding) == set(prior["binding"]) and
             {k for k in binding if binding[k] != prior["binding"][k]} <= {"dependencyHash","environmentHash"},
             "media-review-nonmetadata-drift")
        need([img["name"] for img in images] == [img["name"] for img in prior["images"]],
             "media-review-frame-inventory")
        manifest = SNAPSHOTS / f"sequence-{state}-env-{env}-{project}-linux.json"
        mate = manifest.with_suffix(".review.json")
        proof_bytes = (root / mate).read_bytes()
        proof = json.loads(proof_bytes)
        need(proof == dict(schemaVersion=1,decision="approved-sequence",sourceCommit=src,sourceTree=tree,
                           bindingSha256=row["bindingSha256"],imagesSha256=row["imagesSha256"],
                           limitations="captured neutral state only; unrelated overlays and states excluded"),
             "media-review-record-mismatch")
        need(json.loads((root / manifest).read_bytes()) == dict(
            schemaVersion=1,binding=binding,images=images,
            review=dict(sourceCommit=src,sourceTree=tree,recordSha256=hashlib.sha256(proof_bytes).hexdigest())
        ), "media-review-manifest-mismatch")
        allowed.update((manifest.as_posix(), mate.as_posix()))
        for old, new in zip(prior["images"], images, strict=True):
            frame_count += 1
            if old != new:
                changes += 1
                need((project,state,old["name"],old["sha256"],new["sha256"])
                     == (PROJECT,STATE,LOGICAL_003,LEGACY_003,APPROVED_003),
                     "media-review-unapproved-frame-change")
                frame = SNAPSHOTS / expected_media_frame_name(manifest, binding, new["name"], new["sha256"])
                need(hashlib.sha256((root / frame).read_bytes()).hexdigest() == APPROVED_003,
                     "media-review-frame-changed")
                allowed.add(frame.as_posix())
    need(frame_count == 141 and changes == 1, "media-review-incomplete-frame-proof")
    return allowed
