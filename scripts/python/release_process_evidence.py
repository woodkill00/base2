"""Structured, safe stage evidence and exact-build validation (POSIX pilot)."""

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile


TAG = re.compile(r"[a-z][a-z0-9-]{0,63}")
SHA = re.compile(r"[0-9a-f]{40}")
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
ABSENT = {"skipped", "blocked", "cancelled", "never-started", "missing-evidence"}
KNOWN_ERRORS = (
    (rb"429 Too Many Requests|toomanyrequests|quota exceeded", "registry-quota"),
    (rb"no such image|pull access denied", "image-unavailable"),
    (rb"(?m)^api-reuse-import-fastapi\s*$", "api-fastapi-unavailable"),
    (rb"(?m)^api-reuse-import-celery\s*$", "api-celery-unavailable"),
    (rb"(?m)^api-reuse-import-psycopg2\s*$", "api-psycopg2-unavailable"),
    (rb"(?m)^api-reuse-unexpected-root\s*$", "api-unexpected-root"),
    (rb"(?m)^api-reuse-entrypoint-unavailable\s*$", "api-entrypoint-unavailable"),
    (rb"AssertionError", "assertion"),
    (rb"(?m)^frontend reuse failed: vite-output-missing\s*$", "vite-output-missing"),
)
REASONS = {"completed", "nonzero-exit", "command-timeout", "launch-error"} | ABSENT | {
    label for _, label in KNOWN_ERRORS
}


def checked_id(value):
    if not isinstance(value, str) or not TAG.fullmatch(value):
        raise ValueError("invalid-stage-id")
    return value


def time_now():
    return datetime.now(timezone.utc).isoformat()


def identity(source, tree, run, attempt):
    if not SHA.fullmatch(source) or not SHA.fullmatch(tree):
        raise ValueError("invalid-source-identity")
    if any(type(x) is not int or not 0 < x < 10**20 for x in (run, attempt)):
        raise ValueError("invalid-run-identity")
    return {"source": source, "tree": tree, "run": run, "attempt": attempt}


def run_stage(binding, stage, command_id, argv, timeout, *, dependency=None):
    """Run argv without a shell. Never put argv, environment or raw output in the receipt."""
    checked_id(stage)
    checked_id(command_id)
    if dependency is not None:
        checked_id(dependency)
    if not 0 < timeout <= 21600:
        raise ValueError("invalid-timeout")
    record = {
        **binding, "stage": stage, "commandId": command_id, "dependency": dependency,
        "startedAt": time_now(), "finishedAt": None, "exitCode": None, "state": None,
        "reason": None, "timeoutSeconds": timeout,
    }
    with tempfile.TemporaryFile() as private:
        try:
            proc = subprocess.Popen(
                argv, stdin=subprocess.DEVNULL, stdout=private, stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        except OSError:
            record.update(state="launch-error", reason="launch-error")
        else:
            try:
                code = proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                proc.wait()
                record.update(state="timeout", reason="command-timeout", exitCode=124)
            else:
                if code == 0:
                    record.update(state="passed", reason="completed", exitCode=0)
                else:
                    end = private.seek(0, os.SEEK_END)
                    private.seek(max(0, end - 65536))
                    tail = private.read(65536)
                    reason = next(
                        (label for pattern, label in KNOWN_ERRORS if re.search(pattern, tail, re.I)),
                        "nonzero-exit",
                    )
                    record.update(state="failed", reason=reason, exitCode=code)
        record["finishedAt"] = time_now()
    return record


def observation(binding, stage, state, *, dependency=None):
    if state not in ABSENT or (state == "blocked") != (dependency is not None):
        raise ValueError("invalid-observation")
    return {
        **binding, "stage": checked_id(stage), "commandId": None,
        "dependency": checked_id(dependency) if dependency else None,
        "startedAt": None, "finishedAt": None, "exitCode": None, "state": state,
        "reason": state, "timeoutSeconds": None,
    }


def required_failures(binding, required, receipts):
    required = list(required)
    records = {}
    for row in receipts:
        stage = checked_id(row["stage"])
        state, reason, code = row["state"], row["reason"], row["exitCode"]
        allowed_keys = set(binding) | {
            "stage", "commandId", "dependency", "startedAt", "finishedAt", "exitCode",
            "state", "reason", "timeoutSeconds",
        }
        if (
            set(row) != allowed_keys or any(row.get(k) != v for k, v in binding.items())
            or stage in records or reason not in REASONS
        ):
            raise ValueError("invalid-or-conflicting-receipt")
        if state in ABSENT:
            if row != observation(binding, stage, state, dependency=row["dependency"]):
                raise ValueError("invalid-observation-receipt")
        else:
            checked_id(row["commandId"])
            if row["dependency"] is not None:
                checked_id(row["dependency"])
            starts, ends = (datetime.fromisoformat(row[k]) for k in ("startedAt", "finishedAt"))
            if starts.tzinfo is None or ends.tzinfo is None or ends < starts:
                raise ValueError("invalid-stage-time")
            if not isinstance(row["timeoutSeconds"], (int, float)) or not 0 < row["timeoutSeconds"] <= 21600:
                raise ValueError("invalid-stage-budget")
            valid = (
                (state == "passed" and type(code) is int and code == 0 and reason == "completed")
                or (state == "failed" and type(code) is int and code != 0
                    and reason in {"nonzero-exit"} | {label for _, label in KNOWN_ERRORS})
                or (state == "timeout" and code == 124 and reason == "command-timeout")
                or (state == "launch-error" and code is None and reason == "launch-error")
            )
            if not valid:
                raise ValueError("invalid-stage-outcome")
        records[stage] = row
    if len(required) != len(set(required)) or not required:
        raise ValueError("invalid-required-plan")
    def effective_state(stage, visited):
        if stage in visited:
            raise ValueError("dependency-cycle")
        row = records.get(stage)
        if row is None:
            return "missing-evidence"
        if row["state"] != "passed":
            return row["state"]
        dependency = row["dependency"]
        if dependency and effective_state(dependency, visited | {stage}) != "passed":
            return "blocked"
        return "passed"

    states = {stage: effective_state(checked_id(stage), set()) for stage in required}
    return {stage: state for stage, state in states.items() if state != "passed"}


def validate_build(expected, actual, artifact):
    """Check identity and bytes, not merely a matching tag or cached filename."""
    keys = {"source", "tree", "inputs", "toolchain", "platform", "trust"}
    if set(expected) != keys or set(actual) != keys | {"artifactDigest"}:
        raise ValueError("invalid-build-receipt")
    if any(not SHA.fullmatch(expected[k]) for k in ("source", "tree")):
        raise ValueError("invalid-build-source")
    if any(not DIGEST.fullmatch(expected[k]) for k in ("inputs", "toolchain")):
        raise ValueError("invalid-build-inputs")
    if expected["trust"] not in {"trusted-branch", "untrusted-pr"}:
        raise ValueError("invalid-build-trust")
    checked_id(expected["platform"])
    if any(actual.get(k) != expected[k] for k in keys):
        raise ValueError("build-inputs-changed")
    with Path(artifact).open("rb") as stream:
        actual_digest = "sha256:" + hashlib.file_digest(stream, "sha256").hexdigest()
    if actual_digest != actual["artifactDigest"]:
        raise ValueError("build-artifact-digest-mismatch")
    return actual_digest


def canary(binding, directory):
    receipts = [
        run_stage(binding, "pass", "python-fixture", [sys.executable, "-c", "print('ok')"], 4),
        run_stage(binding, "quota", "python-fixture",
                  [sys.executable, "-c", "print('429 Too Many Requests SYNTHETIC_PRIVATE_MARKER'); raise SystemExit(19)"], 4),
        run_stage(binding, "timeout", "python-fixture",
                  [sys.executable, "-c", "import time; time.sleep(30)"], 0.15),
        run_stage(binding, "launch", "missing-command-fixture", ["/nonexistent-release-canary-command"], 4),
    ]
    receipts += [observation(binding, state, state, dependency="quota" if state == "blocked" else None)
                 for state in sorted(ABSENT - {"missing-evidence"})]
    expected = {
        "quota": "failed", "timeout": "timeout", "launch": "launch-error", "blocked": "blocked",
        "skipped": "skipped", "cancelled": "cancelled", "never-started": "never-started",
        "unobserved": "missing-evidence",
    }
    actual = required_failures(binding, ["pass", *expected], receipts)
    payload = json.dumps({"schemaVersion": 1, "stages": receipts, "requiredFailures": actual}, indent=2) + "\n"
    if actual != expected or receipts[1]["reason"] != "registry-quota" or "SYNTHETIC_PRIVATE_MARKER" in payload:
        raise RuntimeError("canary-evidence-mismatch")
    directory.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=directory, delete=False) as stream:
        stream.write(payload)
        temp_path = Path(stream.name)
    os.replace(temp_path, directory / "release-process-canary.json")
    print("Release process canary passed; deliberate fixture failures retained.")


if __name__ == "__main__":
    args = argparse.ArgumentParser()
    args.add_argument("--source", required=True)
    args.add_argument("--tree", required=True)
    args.add_argument("--run", required=True, type=int)
    args.add_argument("--attempt", required=True, type=int)
    args.add_argument("--out", required=True, type=Path)
    opts = args.parse_args()
    canary(identity(opts.source, opts.tree, opts.run, opts.attempt), opts.out)
