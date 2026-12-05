"""Publish bounded Workspace start markers, never private command output."""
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

CHECK = "workspace-visual-release"
LOG = CHECK + ".log"
LIMIT = 512 * 1024
CASES = {
    "synthetic workspace fixture vocabulary is complete and explicit": "fixture",
    "workspace records and schema are accessible, responsive, and visually stable": "records-schema",
    "workspace imports and exports are accessible, responsive, and visually stable": "imports-exports",
    "selected record editing stays contained and saves or discards explicitly": "selected-edit",
    "workspace workflow confirmations cancel without mutation": "confirmation-cancel",
}
PROJECTS = set("""
    chromium-compact chromium-phone-dpr3 chromium-landscape-touch chromium-tablet
    chromium-desktop chromium-ultrawide chromium-large-text chromium-400-zoom
    chromium-light chromium-high-contrast firefox-desktop webkit-mobile
""".split())
TOTAL = len(PROJECTS) * len(CASES)
CSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
START = re.compile(
    r"^\[(\d{1,2})/(\d{1,2})\] \[([a-z0-9-]{1,48})\] › "
    r"e2e/workspace/workspace-release\.spec\.ts:\d{1,4}:\d{1,3} › "
    r"([^\x00-\x1f\x7f]{1,105})$"
)
FENCE = re.compile(r"^=== attempt ([1-3]) (timeout after [1-9][0-9]{0,5} seconds|exit -?[0-9]{1,3}) ===$")


def summarize(raw: bytes, *, attempts: int, exit_code: int | None, timeout_seconds: int) -> dict:
    """Attempts and outcomes come from the gate receipt; start markers are observations."""
    if len(raw) > LIMIT:
        return {"observation": "log-over-budget", "attempts": []}
    records = []
    for line in CSI.sub("", raw.decode("utf-8", errors="replace")).splitlines():
        fence = FENCE.fullmatch(line)
        if fence:
            ordinal, outcome = fence.groups()
            if int(ordinal) != len(records) + 1 or len(records) >= attempts:
                return {"observation": "attempt-boundaries-unverified", "attempts": []}
            if outcome.startswith("timeout") and outcome != f"timeout after {timeout_seconds} seconds":
                return {"observation": "attempt-boundaries-unverified", "attempts": []}
            records.append((outcome, {}))
            continue
        match = START.fullmatch(line)
        if not records or not match:
            continue
        index, total, project, title = match.groups()
        index = int(index)
        if int(total) != TOTAL or not 1 <= index <= TOTAL or project not in PROJECTS or title not in CASES:
            continue
        markers = records[-1][1]
        marker = (project, CASES[title])
        if index in markers and markers[index] == marker:
            continue
        if (markers and index <= max(markers)) or marker in markers.values():
            return {"observation": "ambiguous-start-markers", "attempts": []}
        markers[index] = marker
    terminal = f"timeout after {timeout_seconds} seconds" if exit_code is None else f"exit {exit_code}"
    if len(records) != attempts or not records or records[-1][0] != terminal:
        return {"observation": "attempt-boundaries-unverified", "attempts": []}
    rows = []
    for number, (outcome, markers) in enumerate(records, 1):
        row = {
            "attempt": number,
            "outcome": "timeout" if outcome.startswith("timeout") else "exit",
            "exitCode": None if outcome.startswith("timeout") else int(outcome.split()[1]),
            "observedStarts": len(markers),
        }
        if markers:
            last = max(markers)
            row["lastObservedStart"] = {
                "ordinal": last, "project": markers[last][0], "case": markers[last][1],
            }
        rows.append(row)
    return {"observation": "starts-observed" if any(r["observedStarts"] for r in rows) else "no-start-markers",
            "attempts": rows}


def read_log(root: Path, directory: Path, row: dict) -> bytes | None:
    if row.get("artifact") != LOG:
        raise ValueError("Workspace log name mismatch")
    size = row["artifactSize"]
    if type(size) is not int or size < 0:
        raise ValueError("Invalid Workspace log size")
    if size > LIMIT:
        return None
    fd = open_private_directory(directory, root, create=False)
    try:
        member = os.open(LOG, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        with os.fdopen(member, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_nlink != 1:
                raise ValueError("Unsafe Workspace log")
            if stat.S_IMODE(info.st_mode) != 0o600:
                raise ValueError("Unsafe Workspace log permissions")
            raw = stream.read(LIMIT + 1)
    finally:
        os.close(fd)
    if len(raw) != size or hashlib.sha256(raw).hexdigest() != row["artifactSha256"]:
        raise ValueError("Workspace log no longer matches validated receipt")
    return raw


def project(root: Path, summary_file: Path) -> dict:
    summary_bytes = summary_file.read_bytes()
    summary = json.loads(summary_bytes)
    binding = {key: summary[key] for key in (
        "headCommit", "baseCommit", "sourceTree", "githubRunId", "githubRunAttempt", "manifestSha256",
    )}
    target, = [entry for entry in summary["checks"] if entry["id"] == CHECK]
    report = {
        "schemaVersion": 1, **binding,
        "gateSummarySha256": hashlib.sha256(summary_bytes).hexdigest(),
        "check": CHECK, "gateStatus": target["status"], "gateReason": target["reason"],
        "expectedStarts": TOTAL,
    }
    if target["status"] not in {"passed", "failed"}:
        return {**report, "observation": "check-not-observed", "attempts": []}
    path, = sorted(root.glob(".artifacts/complete-gate/*/result.json"))
    private = validate_gate_evidence(path, root)
    if private["sourceCommit"] != binding["headCommit"]:
        raise ValueError("Workspace receipt source mismatch")
    row, = [entry for entry in private["checks"] if entry["id"] == CHECK]
    for field in ("status", "exitCode", "attempts", "startedAt", "finishedAt"):
        if row[field] != target[field]:
            raise ValueError("Workspace execution does not match the public receipt")
    manifest_bytes = (root / "scripts/config/complete-gate-v1.json").read_bytes()
    manifest = json.loads(manifest_bytes)
    if (hashlib.sha256(manifest_bytes).hexdigest() != binding["manifestSha256"]
            or manifest_definition_sha256(manifest) != private["manifestDefinitionSha256"]):
        raise ValueError("Workspace gate manifest mismatch")
    item, = [entry for entry in manifest["checks"] if entry["id"] == CHECK]
    raw = read_log(root, path.parent, row)
    result = ({"observation": "log-over-budget", "attempts": []} if raw is None else
              summarize(raw, attempts=row["attempts"], exit_code=row["exitCode"],
                        timeout_seconds=item["timeoutSeconds"]))
    return {**report, "timeoutSeconds": item["timeoutSeconds"], **result}


def main() -> None:
    try:
        directory = Path(os.environ["RUNNER_TEMP"]) / "complete-gate-evidence"
        report = project(Path.cwd(), directory / "gate-summary.json")
        with (directory / "workspace-progress.json.pending").open("x", encoding="utf-8") as stream:
            json.dump(report, stream, ensure_ascii=True, separators=(",", ":"))
            stream.write("\n")
        (directory / "workspace-progress.json.pending").rename(directory / "workspace-progress.json")
        print(f"Workspace progress: {report['observation']}")
        for row in report["attempts"]:
            if "lastObservedStart" in row:
                last = row["lastObservedStart"]
                print(f"Attempt {row['attempt']}: last observed start {last['ordinal']}/{TOTAL}, "
                      f"{last['project']}/{last['case']} (not a test verdict)")
    except Exception:
        raise SystemExit("workspace_progress_evidence_validation_failed") from None


if __name__ == "__main__":
    main()
