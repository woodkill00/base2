#!/usr/bin/env python3
"""Renew unchanged media references only after a clean-source comparison run.

This cannot approve changed baselines or a redesign. Those need separate review.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import uuid
from pathlib import Path

if __package__:
    from .media_reference_paths import expected_media_frame_name
else:
    from media_reference_paths import expected_media_frame_name

ROOT = Path(__file__).resolve().parents[2]
REVIEW = "specs/105-universal-media-library/visual-review.json"
SNAPSHOTS = "react-app/e2e/media/media-release.spec.ts-snapshots"


def validate_results(report: dict) -> None:
    if not isinstance(report, dict) or not isinstance(report.get("stats"), dict):
        raise ValueError("media_review_invalid_report")
    stats = report["stats"]
    if report.get("errors") or any(
        type(stats.get(key)) is not int or stats.get(key) != expected
        for key, expected in {"expected": 24, "skipped": 12, "unexpected": 0, "flaky": 0}.items()
    ):
        raise ValueError("media_review_requires_complete_nonflaky_matrix")


def git(*args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()


def clean_source() -> str:
    if git("status", "--porcelain=v1", "--untracked-files=all"):
        raise ValueError("media_review_requires_clean_committed_source")
    return git("rev-parse", "HEAD")


def validate_snapshot_inventory(directory: Path, approved_stills: list[str]) -> tuple[int, int]:
    """Keep the legacy review inventory separate from verified sequence files."""
    still_name = re.compile(r"media-(?:library|detail|picker)-[a-z0-9-]+-linux[.]png")
    sequence_name = re.compile(r"sequence-[a-z0-9-]+-linux[.]json")
    scope_name = re.compile(r"[a-z0-9-]{1,60}")
    paths = {p.name: p for p in directory.glob("*.png")}
    if any(p.is_symlink() or not p.is_file() for p in paths.values()):
        raise ValueError("media_reference_file_not_regular")
    stills = sorted(n for n in paths if still_name.fullmatch(n))
    if stills != approved_stills or len(stills) != 24:
        raise ValueError("media_reference_inventory_changed")

    proven = set()
    pairs = {}
    for manifest in sorted(directory.glob("sequence-*.json")):
        if manifest.name.endswith(".review.json"):
            continue
        if not sequence_name.fullmatch(manifest.name) or manifest.is_symlink():
            raise ValueError("media_sequence_manifest_invalid")
        review = manifest.with_suffix(".review.json")
        if not review.is_file() or review.is_symlink():
            raise ValueError("media_sequence_review_missing")
        pairs[review.name] = review
        try:
            data = json.loads(manifest.read_bytes())
            proof_bytes = review.read_bytes()
            proof = json.loads(proof_bytes)
            binding = data["binding"]
            images = data["images"]
            state, project = binding["state"], binding["project"]
            if (
                data["schemaVersion"] != 1
                or not scope_name.fullmatch(project)
                or not re.fullmatch(r"media-(?:library|picker|detail-(?:ready|pending|deleted|restored))", state)
                or not manifest.name.endswith(f"-{project}-linux.json")
                or not isinstance(images, list)
                or not 1 <= len(images) <= 64
                or hashlib.sha256(proof_bytes).hexdigest() != data["review"]["recordSha256"]
                or proof["decision"] != "approved-sequence"
                or any(proof[k] != data["review"][k] for k in ("sourceCommit", "sourceTree"))
            ):
                raise ValueError("media_sequence_review_invalid")
            canonical = lambda value: json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
            if (hashlib.sha256(canonical(images)).hexdigest() != proof["imagesSha256"]
                or hashlib.sha256(canonical(binding)).hexdigest() != proof["bindingSha256"]):
                raise ValueError("media_sequence_review_invalid")
            seen = set()
            for image in images:
                name, digest = image["name"], image["sha256"]
                if (not re.fullmatch(rf"sequence-{state}-(?:overview|[0-9]{{3}})[.]png", name)
                    or name in seen or not re.fullmatch(r"[0-9a-f]{64}", digest)):
                    raise ValueError("media_sequence_frame_invalid")
                seen.add(name)
                actual = expected_media_frame_name(manifest, binding, name, digest)
                if actual not in paths or hashlib.sha256(paths[actual].read_bytes()).hexdigest() != digest:
                    raise ValueError("media_sequence_frame_changed")
                proven.add(actual)
        except (KeyError, TypeError, json.JSONDecodeError) as exc:
            raise ValueError("media_sequence_manifest_invalid") from exc
    if set(paths) != set(stills) | proven:
        raise ValueError("media_sequence_inventory_unreviewed")
    if set(pairs) != {p.name for p in directory.glob("sequence-*.review.json")}:
        raise ValueError("media_sequence_review_unpaired")
    return len(stills), len(proven)


def source_identity() -> tuple[str, str]:
    source = clean_source()
    return source, git("rev-parse", f"{source}^{{tree}}")


def verify_references(previous: dict, source: str) -> None:
    origin = previous["sourceCommit"]
    if not re.fullmatch(r"[0-9a-f]{40}", origin):
        raise ValueError("media_review_invalid_previous_source")
    try:
        ancestor = git("merge-base", origin, source)
    except subprocess.CalledProcessError as error:
        raise ValueError("media_review_previous_source_not_ancestor") from error
    if ancestor != origin:
        raise ValueError("media_review_previous_source_not_ancestor")
    if git("diff", "--name-only", origin, source, "--", SNAPSHOTS):
        raise ValueError("changed_media_references_require_separate_review")
    stills, sequences = validate_snapshot_inventory(ROOT / SNAPSHOTS, previous["screenshots"])
    print(f"media_review_inventory:stills={stills}:sequence_frames={sequences}", flush=True)


def capture_output(evidence: Path, stdout: str | bytes | None, stderr: str | bytes | None) -> None:
    for path, value in (("runner.json", stdout), ("runner.stderr.log", stderr)):
        if isinstance(value, bytes):
            value = value.decode(errors="replace")
        (evidence / path).write_text(value or "", encoding="utf-8")


def renew() -> None:
    evidence = ROOT / ".artifacts" / "media-review-renewal" / uuid.uuid4().hex
    evidence.mkdir(mode=0o700, parents=True)
    receipt: dict[str, object] = {"status": "failed", "stage": "source-preflight"}

    def stage(name: str) -> None:
        receipt["stage"] = name
        (evidence / "receipt.json").write_text(json.dumps(receipt, indent=2) + "\n")

    try:
        stage("source-preflight")
        source, tree = source_identity()
        receipt.update(sourceCommit=source, sourceTree=tree)
        stage("reference-inventory")
        previous = json.loads((ROOT / REVIEW).read_text())
        verify_references(previous, source)
        stage("native-comparison")
        env = os.environ.copy()
        env.pop("PW_TEST_CONNECT_WS_ENDPOINT", None)
        env.pop("PLAYWRIGHT_JSON_OUTPUT_FILE", None)
        env.pop("PLAYWRIGHT_JSON_OUTPUT_NAME", None)
        env.pop("PLAYWRIGHT_JSON_OUTPUT_DIR", None)
        try:
            result = subprocess.run(
                ["npm", "run", "test:media-release", "--", "--reporter=json",
                 "--update-snapshots=none", "--output", str(evidence / "test-output")],
                cwd=ROOT / "react-app", env=env, text=True, capture_output=True, timeout=300,
            )
        except subprocess.TimeoutExpired as error:
            capture_output(evidence, error.stdout, error.stderr)
            raise ValueError("media_comparison_timeout_see_private_evidence") from error
        except OSError as error:
            capture_output(evidence, "", str(error))
            raise ValueError("media_comparison_launch_failed_see_private_evidence") from error
        capture_output(evidence, result.stdout, result.stderr)
        receipt["exitCode"] = result.returncode
        if result.returncode:
            raise ValueError("media_comparison_failed_see_private_evidence")

        stage("validate-native-report")
        try:
            validate_results(json.loads(result.stdout))
        except json.JSONDecodeError as error:
            raise ValueError("media_review_invalid_report") from error
        stage("source-postflight")
        if source_identity() != (source, tree):
            raise ValueError("media_source_changed_during_review")
        verify_references(previous, source)
        stage("write-review")
        previous["sourceCommit"] = source
        (ROOT / REVIEW).write_text(json.dumps(previous, indent=2) + "\n")
        receipt["status"] = "passed"
        stage("complete")
    except Exception as error:
        receipt["reason"] = (
            str(error) if isinstance(error, ValueError) and re.fullmatch(r"media_[a-z_]+", str(error))
            else type(error).__name__
        )
        stage(str(receipt["stage"]))
        raise
    print("media_review_renewed:24_passed:12_intentional_exclusions:unchanged_references")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirm-reviewed-no-design-change", action="store_true", required=True)
    parser.parse_args()
    renew()


if __name__ == "__main__":
    main()
