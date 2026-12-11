"""Project fixed first-attempt reason codes from authenticated local gate logs.

The independent sidecar never changes the gate verdict, guesses at an unstarted
check, or copies command output to a public artifact.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import stat

from scripts.python.run_complete_gate import (
    manifest_definition_sha256, open_private_directory, validate_gate_evidence,
)

LIMIT = 512 * 1024
TOTAL_LIMIT = 64 * 1024 * 1024
SUMMARY_LIMIT = 1024 * 1024
MAX_CHECKS = 512
SHA = re.compile(r"[0-9a-f]{40}")
ID = re.compile(r"[a-z][a-z0-9-]{0,99}")
DIGEST = re.compile(r"[0-9a-f]{64}")
RUN = re.compile(r"[1-9][0-9]{0,19}")
BINDING = ("headCommit", "baseCommit", "sourceTree", "githubRunId", "githubRunAttempt")
ROW_FIELDS = ("status", "exitCode", "attempts", "startedAt", "finishedAt")
FENCE = re.compile(
    rb"=== attempt ([1-3]) (?:exit (-?[0-9]{1,3})|timeout after ([1-9][0-9]{0,5}) seconds) ==="
)


class ValidationBudgetExceeded(ValueError):
    pass


def first_attempt(raw: bytes, *, attempts: int, exit_code: int | None, timeout: int) -> dict:
    """Verify all emitted fences before interpreting the first one."""
    if len(raw) > LIMIT:
        return {"observation": "log-over-budget"}
    if type(attempts) is not int or not 1 <= attempts <= 3:
        return {"observation": "attempt-boundaries-unverified"}
    rows = []
    for index, line in enumerate(raw.split(b"\n")):
        match = FENCE.fullmatch(line)
        if (index == 0 or line.startswith(b"=== attempt ")) and not match:
            return {"observation": "attempt-boundaries-unverified"}
        if not match:
            continue
        number, code, duration = match.groups()
        code = int(code) if code is not None else None
        if (int(number) != len(rows) + 1 or len(rows) >= attempts
                or (code is not None and not -255 <= code <= 255)
                or (duration is not None and int(duration) != timeout)):
            return {"observation": "attempt-boundaries-unverified"}
        rows.append(code)
    if len(rows) != attempts or rows[-1] != exit_code or rows[0] == 0:
        return {"observation": "attempt-boundaries-unverified"}
    reason = "timeout" if rows[0] is None else "process-signal" if rows[0] < 0 else "nonzero-exit"
    return {"observation": "first-attempt-observed", "firstAttemptReason": reason, "firstAttemptExitCode": rows[0]}


def safe_stat(info, *, mode: int = 0o600) -> None:
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_nlink != 1
            or stat.S_IMODE(info.st_mode) != mode):
        raise ValueError("unsafe_private_file")


def safe_read(fd: int, name: str, limit: int) -> bytes:
    member = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, dir_fd=fd)
    with os.fdopen(member, "rb") as stream:
        info = os.fstat(stream.fileno())
        safe_stat(info)
        if not 0 <= info.st_size <= limit:
            raise ValidationBudgetExceeded()
        data = stream.read(limit + 1)
        if len(data) > limit or len(data) != info.st_size:
            raise ValueError("unstable_private_file")
        return data


def preflight_private_budget(fd: int) -> None:
    # Bound the repository's general validator before letting it hash any files.
    receipt = json.loads(safe_read(fd, "result.json", SUMMARY_LIMIT))
    rows = receipt["checks"]
    if not isinstance(rows, list) or len(rows) > MAX_CHECKS:
        raise ValueError("private_inventory_invalid")
    total = 0
    seen = set()
    for row in rows:
        name = row.get("artifact")
        if name is None:
            continue
        check_id, size = row["id"], row["artifactSize"]
        if (not isinstance(check_id, str) or not ID.fullmatch(check_id) or name != check_id + ".log"
                or type(size) is not int or size < 0 or name in seen):
            raise ValueError("private_log_metadata_invalid")
        seen.add(name)
        info = os.stat(name, dir_fd=fd, follow_symlinks=False)
        safe_stat(info)
        if info.st_size != size:
            raise ValueError("private_log_size_mismatch")
        total += info.st_size
        if total > TOTAL_LIMIT:
            raise ValidationBudgetExceeded()


def indexed(rows: list) -> dict[str, dict]:
    if not isinstance(rows, list) or len(rows) > MAX_CHECKS:
        raise ValueError("invalid_inventory")
    result = {}
    for row in rows:
        cid = row["id"]
        if not isinstance(cid, str) or not ID.fullmatch(cid) or cid in result:
            raise ValueError("invalid_check_id")
        result[cid] = row
    return result


def project(root: Path, summary_file: Path, *, expected: dict) -> dict:
    with summary_file.open("rb") as stream:
        summary_bytes = stream.read(SUMMARY_LIMIT + 1)
    if len(summary_bytes) > SUMMARY_LIMIT:
        raise ValueError("summary_over_budget")
    summary = json.loads(summary_bytes)
    binding = {key: summary[key] for key in BINDING}
    if (binding != expected or not all(SHA.fullmatch(binding[k]) for k in BINDING[:3])
            or not RUN.fullmatch(binding["githubRunId"])
            or type(binding["githubRunAttempt"]) is not int or binding["githubRunAttempt"] < 1):
        raise ValueError("wrong_source_binding")
    manifest_bytes = (root / "scripts/config/complete-gate-v1.json").read_bytes()
    manifest = json.loads(manifest_bytes)
    manifest_digest = hashlib.sha256(manifest_bytes).hexdigest()
    if summary["manifestSha256"] != manifest_digest:
        raise ValueError("wrong_manifest_binding")
    check_items = indexed(manifest["checks"])
    public = indexed(summary["checks"])
    if public.keys() != check_items.keys():
        raise ValueError("wrong_check_inventory")
    wanted = [cid for cid, row in public.items()
              if row["status"] == "failed" or (row["status"] == "passed" and row["attempts"] > 1)]
    output = {
        "schemaVersion": 1, **binding, "manifestSha256": manifest_digest,
        "gateSummarySha256": hashlib.sha256(summary_bytes).hexdigest(), "checks": [],
    }
    if all(row["status"] in {"unobserved", "not_run", "unavailable"} for row in public.values()):
        return {**output, "observation": "no-observed-execution"}
    if not wanted:
        return {**output, "observation": "no-failed-or-retried-checks"}
    receipts = sorted(root.glob(".artifacts/complete-gate/*/result.json"))
    if not receipts:
        return {**output, "observation": "private-receipt-unavailable"}
    if len(receipts) != 1:
        raise ValueError("ambiguous_private_receipt")
    receipt, = receipts
    fd = open_private_directory(receipt.parent, root, create=False)
    try:
        try:
            preflight_private_budget(fd)
        except ValidationBudgetExceeded:
            return {**output, "observation": "private-validation-over-budget"}
        private = validate_gate_evidence(receipt, root)
        if (private["sourceCommit"] != binding["headCommit"]
                or private["manifestDefinitionSha256"] != manifest_definition_sha256(manifest)):
            raise ValueError("wrong_private_binding")
        private_rows = indexed(private["checks"])
        if public.keys() != private_rows.keys():
            raise ValueError("wrong_private_inventory")
        for cid, row in private_rows.items():
            if any(row.get(k) != public[cid].get(k) for k in ROW_FIELDS):
                raise ValueError("wrong_private_row")
        for cid in wanted:
            row = private_rows[cid]
            item = check_items[cid]
            if row["artifact"] != cid + ".log":
                raise ValueError("wrong_log_binding")
            entry = {"id": cid, "status": row["status"], "attempts": row["attempts"]}
            try:
                raw = safe_read(fd, row["artifact"], LIMIT)
            except ValidationBudgetExceeded:
                output["checks"].append({**entry, "observation": "log-over-budget"})
                continue
            checksum = row["artifactSha256"]
            if (not DIGEST.fullmatch(checksum) or len(raw) != row["artifactSize"]
                    or hashlib.sha256(raw).hexdigest() != checksum):
                raise ValueError("log_mismatch")
            observation = first_attempt(raw, attempts=row["attempts"], exit_code=row["exitCode"],
                                        timeout=item["timeoutSeconds"])
            output["checks"].append({**entry, **observation})
    finally:
        os.close(fd)
    return {**output, "observation": "validated-private-receipt"}


def main() -> None:
    try:
        directory = Path(os.environ["RUNNER_TEMP"]) / "complete-gate-evidence"
        report = project(Path.cwd(), directory / "gate-summary.json", expected={
            "headCommit": os.environ["EXPECTED_SHA"], "baseCommit": os.environ["BASE_SHA"],
            "sourceTree": os.environ["SOURCE_TREE"], "githubRunId": os.environ["GITHUB_RUN_ID"],
            "githubRunAttempt": int(os.environ["GITHUB_RUN_ATTEMPT"]),
        })
        with (directory / "first-attempt.json.pending").open("x", encoding="utf-8") as stream:
            json.dump(report, stream, ensure_ascii=True, separators=(",", ":"))
            stream.write("\n")
        (directory / "first-attempt.json.pending").rename(directory / "first-attempt.json")
        print(f"First-attempt sidecar: {report['observation']}; {len(report['checks'])} bounded observations.")
    except Exception:
        raise SystemExit("first_attempt_evidence_validation_failed") from None


if __name__ == "__main__":
    main()
