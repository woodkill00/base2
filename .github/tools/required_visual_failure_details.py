"""Project bounded, source-bound browser failure categories without exporting raw logs."""
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from scripts.python.run_complete_gate import validate_gate_evidence
from visual_evidence_summary import classify, json_read, SCOPE

CHECKS = ("feature-110-volcano", "feature-113-user-journeys",
          "media-library-visual-release", "workspace-visual-release")
MARKERS = {
    "invalid-reference-set": "invalid-reference-set",
    "missing-reference-set": "missing-reference-set",
    "pixel-mismatch": "pixel-mismatch",
    "runner-fingerprint-mismatch": "sequence-reference-environment-mismatch",
    "browser-launch": "browserType.launch",
    "provenance-ancestry": "merge-base --is-ancestor",
    "connection-refused": "ERR_CONNECTION_REFUSED",
    "test-timeout": "TimeoutError",
    "runtime-identity-unavailable": "runtime identity unavailable",
    "pixel-diff": "different pixels",
    "received-expected-assertion": "expect(received)",
}
HEX64 = re.compile(r"[0-9a-f]{64}")
LIMIT = 2 * 1024 * 1024


def marker_counts(data):
    return {name: data.count(tag.encode()) for name, tag in MARKERS.items()
            if tag.encode() in data}


def verified_read(path, sha, limit):
    if path.is_symlink():
        raise ValueError("unexpected link")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit or (sha and hashlib.sha256(data).hexdigest() != sha):
        raise ValueError("file exceeds budget or differs from receipt")
    return data


def binding_details(root, source, tree, run, attempt):
    counts = Counter()
    mismatches = {}
    visited = 0
    for out in (root / ".artifacts", root / "react-app" / "test-results", root / "test-results"):
        if not out.is_dir() or out.is_symlink():
            continue
        for dirname, dirs, files in os.walk(out, followlinks=False):
            dirs[:] = sorted(d for d in dirs if not d.startswith("."))
            visited += len(dirs) + len(files)
            if visited > 30_000:
                return dict(counts), list(mismatches.values()), True
            for basename in sorted(files):
                if not re.fullmatch(r"sequence-[a-z0-9-]{1,180}\.json", basename):
                    continue
                try:
                    row = json_read(verified_read(Path(dirname) / basename, None, 512 * 1024))
                    if not isinstance(row, dict) or row.get("kind") != "sequence-comparison":
                        continue
                    if tuple(row.get(k) for k in ("sourceCommit","sourceTree","runId","attempt")) != (source,tree,run,attempt):
                        continue
                    path, reason, fields = classify(root, row)
                    counts[reason] += 1
                    if not isinstance(path, str) or not SCOPE.fullmatch(path) or reason == "no-reference-error":
                        continue
                    item = {"scope": path, "reason": reason, "differingFields": fields}
                    for field in ("dependencyHash", "environmentHash"):
                        value = (row.get("binding") or {}).get(field)
                        if isinstance(value, str) and HEX64.fullmatch(value):
                            item[field] = value
                    key = json.dumps(item, sort_keys=True)
                    if len(mismatches) < 240 or key in mismatches:
                        mismatches[key] = item
                except (OSError, ValueError, TypeError, AttributeError, RecursionError):
                    counts["receipt-unreadable"] += 1
    return dict(counts), list(mismatches.values()), False


def project(root, directory):
    summary_raw = verified_read(directory / "gate-summary.json", None, LIMIT)
    summary = json_read(summary_raw)
    source, tree, run, attempt = (summary[k] for k in
        ("headCommit","sourceTree","githubRunId","githubRunAttempt"))
    head_ref = lambda ref: subprocess.check_output(
        ["git","rev-parse",ref], cwd=root, text=True, timeout=10).strip()
    if (source, tree, run, attempt) != (
        head_ref("HEAD"), head_ref("HEAD^{tree}"),
        os.environ["GITHUB_RUN_ID"], int(os.environ["GITHUB_RUN_ATTEMPT"])):
        raise ValueError("gate summary identity mismatched")
    private_path, = sorted(root.glob(".artifacts/complete-gate/*/result.json"))
    private = validate_gate_evidence(private_path, root)
    if private["sourceCommit"] != source:
        raise ValueError("private evidence source mismatched")
    indexed = {x["id"]: x for x in private["checks"]}
    public = {x["id"]: x for x in summary["checks"]}
    checks = []
    for key in CHECKS:
        old, published = indexed[key], public[key]
        if any(old[field] != published[field] for field in ("status","exitCode","attempts","startedAt","finishedAt")):
            raise ValueError("private and public result disagreed")
        line = {k: old[k] for k in ("id","status","exitCode","attempts")}
        if old["status"] == "failed" and old.get("artifact") == key + ".log":
            line["logSha256"] = old["artifactSha256"]
            line["logSize"] = old["artifactSize"]
            if old["artifactSize"] <= LIMIT:
                line["markers"] = marker_counts(verified_read(
                    private_path.parent / old["artifact"], old["artifactSha256"], LIMIT))
            else:
                line["observation"] = "log-over-budget"
        checks.append(line)
    counts, mismatches, truncated = binding_details(root, source, tree, run, str(attempt))
    return {"schemaVersion": 1, "headCommit": source, "sourceTree": tree,
            "githubRunId": run, "githubRunAttempt": attempt,
            "gateSummarySha256": hashlib.sha256(summary_raw).hexdigest(),
            "checks": checks, "receiptCounts": counts, "receiptScanTruncated": truncated,
            "refusals": mismatches}


def main():
    directory = Path(os.environ["RUNNER_TEMP"]) / "complete-gate-evidence"
    try:
        report = project(Path.cwd(), directory)
        with (directory / "visual-failure-detail.json").open("x", encoding="utf-8") as stream:
            json.dump(report, stream, indent=2, ensure_ascii=True)
    except (KeyError, ValueError, OSError, subprocess.SubprocessError):
        sys.exit("Could not verify the gate's visual failure evidence.")


if __name__ == "__main__":
    main()
