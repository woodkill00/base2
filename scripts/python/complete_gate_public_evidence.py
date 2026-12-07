"""Project validated private complete-gate receipts onto the public reporting schema."""

from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime
from pathlib import Path

from digital_ocean.scripts.python.feature_106_repetitions import _validate_existing
from scripts.python.complete_gate_summary import render_failure_summary
from scripts.python.run_complete_gate import (
    SAFE_FAILURE_CAUSES,
    SAFE_FIRST_FAILURE_REASONS,
    manifest_definition_sha256,
    validate_gate_evidence,
    validate_manifest,
)

OUTCOMES = {"success", "failure", "skipped", "cancelled"}
STATES = {"passed", "failed", "not_run", "unavailable"}
SHA = re.compile(r"[a-f0-9]{40}")
RUN = re.compile(r"[1-9][0-9]{0,19}")
TIME = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?Z")


class PublicEvidenceError(ValueError):
    """A fixed public evidence failure category, not a tool error string."""


def timestamps(source: dict) -> dict:
    start, finish = source.get("startedAt"), source.get("finishedAt")
    if not all(isinstance(x, str) and TIME.fullmatch(x) for x in (start, finish)):
        raise PublicEvidenceError("invalid_receipt_time")
    if datetime.fromisoformat(start) > datetime.fromisoformat(finish):
        raise PublicEvidenceError("invalid_receipt_time_order")
    return {"startedAt": start, "finishedAt": finish}


def project(
    root: Path, *, head: str, base: str, tree: str, run_id: str, attempt: str,
    gate_outcome: str, repetitions_outcome: str,
) -> dict:
    """No private log, raw receipt, arbitrary diagnostic, command or host path may leave."""
    if not all(SHA.fullmatch(x) for x in (head, base, tree)):
        raise PublicEvidenceError("invalid_source_binding")
    if not all(RUN.fullmatch(x) for x in (run_id, attempt)):
        raise PublicEvidenceError("invalid_run_binding")
    if gate_outcome not in OUTCOMES or repetitions_outcome not in OUTCOMES:
        raise PublicEvidenceError("invalid_stage_outcome")
    raw = (root / "scripts/config/complete-gate-v1.json").read_bytes()
    manifest = json.loads(raw)
    validate_manifest(manifest)
    checks = {item["id"]: item for item in manifest["checks"]}
    if (not checks or len(checks) > 512
            or not any(item["required"] is True for item in checks.values())
            or any(type(item["required"]) is not bool for item in checks.values())):
        raise PublicEvidenceError("invalid_gate_inventory")
    receipts = sorted(root.glob(".artifacts/complete-gate/*/result.json"))
    if len(receipts) > 1:
        raise PublicEvidenceError("multiple_gate_receipts")

    result = {
        "schemaVersion": 1,
        "headCommit": head,
        "baseCommit": base,
        "sourceTree": tree,
        "githubRunId": run_id,
        "githubRunAttempt": int(attempt),
        "manifestSha256": hashlib.sha256(raw).hexdigest(),
        "gateStepOutcome": gate_outcome,
        "repetitionsStepOutcome": repetitions_outcome,
        "requiredChecks": sum(item["required"] for item in checks.values()),
    }
    repetitions = root / ".artifacts/feature-106-repetitions" / head
    if repetitions_outcome == "success" or repetitions.exists() or repetitions.is_symlink():
        _validate_existing(repetitions, head)
    if not receipts:
        if gate_outcome == "success":
            raise PublicEvidenceError("successful_gate_missing_receipt")
        missing = gate_outcome in {"failure", "cancelled"}
        return {
            **result,
            "overallStatus": "incomplete",
            "reason": "gate-receipt-missing" if missing else "gate-not-started",
            "checks": [
                {"id": item["id"], "required": item["required"],
                 "status": "unobserved" if missing else "not_run",
                 "reason": "execution-evidence-missing" if missing else "gate-not-started",
                 "exitCode": None, "attempts": None}
                for item in checks.values()
            ],
        }
    payload = validate_gate_evidence(receipts[0], root)
    if payload.get("sourceCommit") != head:
        raise PublicEvidenceError("gate_source_mismatch")
    rows = payload.get("checks")
    if not isinstance(rows, list) or len(rows) != len(checks):
        raise PublicEvidenceError("gate_inventory_mismatch")
    if {row["id"] for row in rows} != checks.keys():
        raise PublicEvidenceError("gate_inventory_mismatch")
    if payload.get("manifestDefinitionSha256") != manifest_definition_sha256(manifest):
        raise PublicEvidenceError("gate_manifest_digest_mismatch")
    published = {}
    for row in rows:
        cid, status = row["id"], row["status"]
        code, tries = row["exitCode"], row["attempts"]
        if cid in published or cid not in checks or row["required"] is not checks[cid]["required"]:
            raise PublicEvidenceError("gate_inventory_mismatch")
        if (
            status not in STATES
            or (code is not None and (type(code) is not int or not -255 <= code <= 255))
            or type(tries) is not int
            or not 0 <= tries <= 3
            or (status == "passed" and (code != 0 or tries == 0))
            or (status == "failed" and (code == 0 or tries == 0))
            or (status in {"not_run", "unavailable"} and (code is not None or tries != 0))
        ):
            raise PublicEvidenceError("invalid_gate_row")
        cause = row.get("failureCause")
        if cause is not None and (
            not isinstance(cause, str)
            or cause not in SAFE_FAILURE_CAUSES
            or not (status == "failed" or (status == "passed" and tries > 1))
        ):
            raise PublicEvidenceError("invalid_gate_failure_cause")
        first = row.get("firstFailureReason")
        if first is not None and (
            not isinstance(first, str)
            or first not in SAFE_FIRST_FAILURE_REASONS
            or not (status == "failed" or (status == "passed" and tries > 1))
        ):
            raise PublicEvidenceError("invalid_first_failure_reason")
        launch_failed = row.get("launchFailed", False)
        if type(launch_failed) is not bool or (launch_failed and (status != "failed" or code is not None)):
            raise PublicEvidenceError("invalid_gate_launch_result")
        reason = "process-launch-failed" if launch_failed else {
            "passed": "recovered-after-retry" if tries > 1 else "completed",
            "failed": "timeout" if code is None else ("process-signal" if code < 0 else "nonzero-exit"),
            "not_run": "dependency-did-not-pass",
            "unavailable": "required-tool-unavailable",
        }[status]
        published[cid] = {
            "id": cid, "required": row["required"], "status": status, "reason": reason,
            "exitCode": code, "attempts": tries, **timestamps(row),
        }
        if first is not None:
            published[cid]["firstFailureReason"] = first
        if cause is not None:
            published[cid]["firstFailureCause"] = cause
    for cid, row in published.items():
        blocked = [key for key in checks[cid]["dependsOn"] if published[key]["status"] != "passed"]
        if bool(blocked) != (row["status"] == "not_run"):
            raise PublicEvidenceError("inconsistent_gate_dependencies")
        if blocked:
            row["blockedBy"] = blocked
    required = {row["status"] for row in published.values() if row["required"]}
    overall = "failed" if "failed" in required else ("passed" if required == {"passed"} else "incomplete")
    if payload["overallStatus"] != overall or (overall == "passed") != (gate_outcome == "success"):
        raise PublicEvidenceError("gate_outcome_mismatch")
    if overall == "passed" and repetitions_outcome != "success":
        raise PublicEvidenceError("successful_gate_missing_repetitions")
    return {**result, **timestamps(payload), "overallStatus": overall, "checks": list(published.values())}


def main() -> None:
    # Do not let arbitrary exception text from validation appear on public job logs.
    try:
        report = project(
            Path.cwd(), head=os.environ["EXPECTED_SHA"], base=os.environ["BASE_SHA"],
            tree=os.environ["SOURCE_TREE"], run_id=os.environ["GITHUB_RUN_ID"],
            attempt=os.environ["GITHUB_RUN_ATTEMPT"], gate_outcome=os.environ["GATE_OUTCOME"],
            repetitions_outcome=os.environ["REPETITIONS_OUTCOME"],
        )
        destination = Path(os.environ["RUNNER_TEMP"]) / "complete-gate-evidence"
        with (destination / "gate-summary.json.pending").open("x", encoding="utf-8") as stream:
            json.dump(report, stream, ensure_ascii=True, separators=(",", ":"))
            stream.write("\n")
        (destination / "gate-summary.json.pending").rename(destination / "gate-summary.json")
    except PublicEvidenceError as exc:
        raise SystemExit(str(exc)) from None
    except Exception:
        raise SystemExit("complete_gate_private_evidence_validation_failed") from None
    # Only the successfully validated public projection feeds the UI. A
    # presentation-layer error must not change the native gate or its artifact.
    step_summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if step_summary:
        try:
            with Path(step_summary).open("a", encoding="utf-8") as stream:
                stream.write("\n" + render_failure_summary(report))
        except (OSError, TypeError, ValueError, KeyError):
            print("Optional safe gate table unavailable; see the public gate artifact.")



if __name__ == "__main__":
    main()
