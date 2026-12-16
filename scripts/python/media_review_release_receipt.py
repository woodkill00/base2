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


def protected_receipt():
    if not TRUSTED_RECEIPT.exists() and not TRUSTED_RECEIPT.is_symlink():
        return None
    for path in (*reversed(TRUSTED_RECEIPT.parents), TRUSTED_RECEIPT):
        st = path.lstat()
        expected_type = stat.S_ISREG if path == TRUSTED_RECEIPT else stat.S_ISDIR
        need(expected_type(st.st_mode) and st.st_uid == 0 and not st.st_mode & 0o022,
             "media-review-receipt-untrusted")
    need(0 < TRUSTED_RECEIPT.stat().st_size <= 1024 * 1024, "media-review-receipt-size")
    return json.loads(TRUSTED_RECEIPT.read_bytes())


def review_identity(seal: dict):
    auth = seal["authorization"]
    raw = seal["bundleText"].encode("utf-8")
    need(auth.get("purpose") == "media-reference-metadata-only"
         and auth.get("reviewerId") == 43331523 and auth.get("approvalEnvironmentId") == 30904031875
         and auth.get("approvalAttempt") == 1
         and type(auth.get("approvalRunId")) is int and auth["approvalRunId"] > 0
         and HEX40.fullmatch(auth["approvalHeadSha"])
         and hashlib.sha256(raw).hexdigest() == auth.get("bundleSha256"),
         "media-review-authority-mismatch")
    bundle = json.loads(raw)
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
