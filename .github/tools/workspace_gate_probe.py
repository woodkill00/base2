"""Measure one real Workspace suite, never certify the complete release gate."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import tempfile
import time

from workspace_gate_progress import CHECK, CSI, LIMIT, TOTAL, summarize

COMMAND = ["npm", "--prefix", "react-app", "run", "test:workspace-release"]
PROBE_TIMEOUT = 420
EXPECTED = {"passed": 42, "skipped": 18}


def output_counts(raw: bytes) -> dict:
    if len(raw) > LIMIT:
        return {}
    found = {}
    for label in ("passed", "skipped", "failed", "flaky", "did not run", "interrupted"):
        matches = re.findall(
            r"(?m)^\s{0,8}([0-9]{1,3}) " + re.escape(label) + r"(?: \([0-9.hms ]+\))?\s*$",
            CSI.sub("", raw.decode("utf-8", errors="replace")),
        )
        if len(matches) > 1:
            return {}
        if matches:
            found[label] = int(matches[0])
    return found


def source(*args: str) -> str:
    return subprocess.check_output(["git", *args], text=True, timeout=30).strip()


def measure(timeout: int, command: list[str] | None = None) -> tuple[int | None, bytes, float]:
    begun = time.monotonic()
    with tempfile.TemporaryFile() as private_output:
        with subprocess.Popen(command or COMMAND, stdout=private_output, stderr=subprocess.STDOUT,
                              start_new_session=True) as child:
            try:
                code = child.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(child.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                child.wait(timeout=15)
                code = None
        elapsed = round(time.monotonic() - begun, 3)
        private_output.seek(0)
        raw = private_output.read(LIMIT + 1)
    return code, raw, elapsed


def main() -> int:
    temp = Path(os.environ["RUNNER_TEMP"])
    head, base = os.environ["EXPECTED_SHA"], os.environ["BASE_SHA"]
    run, attempt = os.environ["GITHUB_RUN_ID"], os.environ["GITHUB_RUN_ATTEMPT"]
    if (not all(re.fullmatch(r"[a-f0-9]{40}", value) for value in (head, base))
            or not all(re.fullmatch(r"[1-9][0-9]{0,19}", value) for value in (run, attempt))):
        raise ValueError("invalid probe binding")
    tree = source("rev-parse", "HEAD^{tree}")
    if source("rev-parse", "HEAD") != head or source("status", "--porcelain=v1", "--untracked-files=all"):
        raise ValueError("probe source is not exact and clean")
    manifest = Path("scripts/config/complete-gate-v1.json").read_bytes()
    check, = [row for row in json.loads(manifest)["checks"] if row["id"] == CHECK]
    if check["command"] != COMMAND or check["required"] is not True:
        raise ValueError("Workspace command no longer matches expected scope")
    actual_limit = check["timeoutSeconds"]
    if type(actual_limit) is not int or not 0 < actual_limit <= PROBE_TIMEOUT:
        raise ValueError("unexpected gate timeout before probe")
    code, raw, elapsed = measure(PROBE_TIMEOUT)
    fence = (f"=== attempt 1 timeout after {PROBE_TIMEOUT} seconds ===\n" if code is None
             else f"=== attempt 1 exit {code} ===\n")
    details = summarize(fence.encode() + raw, attempts=1, exit_code=code, timeout_seconds=PROBE_TIMEOUT)
    counts = output_counts(raw)
    unchanged = (source("rev-parse", "HEAD") == head
                 and not source("status", "--porcelain=v1", "--untracked-files=all"))
    full_inventory = len(details["attempts"]) == 1 and details["attempts"][0]["observedStarts"] == TOTAL
    passed = code == 0 and counts == EXPECTED and unchanged and full_inventory
    report = {
        "schemaVersion": 1, "scope": "workspace-only-not-release-gate",
        "sourceCommit": head, "sourceTree": tree, "baseCommit": base,
        "githubRunId": run, "githubRunAttempt": int(attempt),
        "manifestSha256": hashlib.sha256(manifest).hexdigest(),
        "check": CHECK, "elapsedSeconds": elapsed, "currentGateTimeoutSeconds": actual_limit,
        "probeTimeoutSeconds": PROBE_TIMEOUT, "exceededCurrentGateBudget": elapsed >= actual_limit,
        "exitCode": code, "sourceUnchanged": unchanged, "counts": counts,
        "status": "passed" if passed else ("timeout" if code is None else "failed"),
        **details,
    }
    pending = temp / "workspace-gate-probe.json.pending"
    with pending.open("x", encoding="utf-8") as out:
        json.dump(report, out, ensure_ascii=True, separators=(",", ":"))
        out.write("\n")
    pending.rename(temp / "workspace-gate-probe.json")
    print(f"Workspace-only: {report['status']}, {elapsed}s, {counts}; not a release verdict.")
    return 0 if passed else 1


if __name__ == "__main__":
    try:
        status = main()
    except Exception:
        raise SystemExit("workspace_gate_probe_evidence_unavailable") from None
    raise SystemExit(status)
