"""Expose only reviewed gate progress tokens; never echo raw input."""
import argparse
import json
from pathlib import Path
import sys

from project_receipt import BASE, trusted_runner

PREFIX = b"BASE2_GATE_EVENT "
ATTEMPT = {
    "attempt_started": {"attempt", "timeoutSeconds"},
    "attempt_timed_out": {"attempt", "hints"},
    "attempt_exited": {"attempt", "exitCode", "hints"},
    "attempt_launch_failed": {"attempt", "errno"},
}
OUTCOME = {
    "passed": {"attempts", "exitCode"},
    "failed": {"attempts", "exitCode"},
    "unavailable": {"attempts", "exitCode", "missingToolCount"},
    "not_run": {"attempts", "exitCode", "blockedBy"},
}


def integer(value, lower, upper):
    return type(value) is int and lower <= value <= upper


def project(data, checks, approved_hints):
    if not isinstance(data, dict):
        return None
    common = {"id", "state", "elapsedSeconds"}
    check, state, elapsed = (data.get(key) for key in ("id", "state", "elapsedSeconds"))
    if not isinstance(check, str) or not isinstance(state, str) or not integer(elapsed, 0, 86400):
        return None
    if check == "gate":
        if (state not in ("admitted", "finished") or set(data) != common | {"checkCount"}
                or not integer(data["checkCount"], len(checks), len(checks))):
            return None
        return data
    if check not in checks:
        return None
    item = checks[check]
    extra = ATTEMPT.get(state) or OUTCOME.get(state)
    if extra is None or set(data) != common | extra:
        return None
    for key, value in data.items():
        if key == "attempt" and not integer(value, 1, 3):
            return None
        if key == "attempts" and not integer(value, 0, 3):
            return None
        if key == "timeoutSeconds" and not integer(value, item["timeoutSeconds"], item["timeoutSeconds"]):
            return None
        if key == "errno" and not integer(value, 0, 4096):
            return None
        if key == "exitCode" and not (value is None or integer(value, -255, 255)):
            return None
        if key == "missingToolCount" and not integer(value, 1, len(item["requiredTools"])):
            return None
        if key in ("hints", "blockedBy"):
            allow = approved_hints if key == "hints" else item["dependsOn"]
            if (not isinstance(value, list) or len(value) > len(allow)
                    or any(not isinstance(label, str) or label not in allow for label in value)
                    or len(set(value)) != len(value)):
                return None
    return data


def stream(source, checks, hints):
    while raw := source.readline(4097):
        if len(raw) > 4096:
            while not raw.endswith(b"\n") and (raw := source.readline(4097)):
                pass
            continue
        if not raw.startswith(PREFIX) or not raw.endswith(b"\n"):
            continue
        try:
            item = project(json.loads(raw[len(PREFIX):]), checks, hints)
        except (ValueError, RecursionError):
            continue
        if item is not None:
            yield {"gateProgress": item}


def reconcile(events, checks):
    """Coverage of the progress receipt is required, not inferred from exit 0."""
    if len(events) < 2 or events[0].get("state") != "admitted" or events[-1].get("state") != "finished":
        return False
    if events[0].get("id") != "gate" or events[-1].get("id") != "gate":
        return False
    seen = {check: [] for check in checks}
    for row in events[1:-1]:
        if row["id"] not in seen:
            return False
        seen[row["id"]].append(row)
    for rows in seen.values():
        if not rows or rows[-1]["state"] not in OUTCOME:
            return False
        final = rows[-1]
        current = None
        completed = 0
        for row in rows[:-1]:
            state = row["state"]
            number = row.get("attempt")
            if state == "attempt_started" and current is None and number == completed + 1:
                current = number
            elif state in ("attempt_exited", "attempt_timed_out") and current is not None and number == current:
                current = None
                completed += 1
            elif state != "attempt_launch_failed" or current is None or number != current:
                return False
        if current is not None or final["attempts"] != completed:
            return False
        if final["state"] in ("unavailable", "not_run") and completed != 0:
            return False
        if final["state"] in ("passed", "failed") and completed == 0:
            return False
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkpoint", type=Path)
    parser.add_argument("--complete", action="store_true")
    args = parser.parse_args()
    runner = trusted_runner()
    checks = {item["id"]: item for item in json.loads((BASE / "complete-gate-v1.json").read_text())["checks"]}
    if args.complete:
        try:
            with args.checkpoint.open(encoding="utf-8") as file:
                rows = []
                for line in file:
                    if len(rows) == 1450 or len(line) > 4096:
                        return 2
                    row = json.loads(line)["gateProgress"]
                    if project(row, checks, runner.DIAGNOSTIC_HINTS) is None:
                        return 2
                    rows.append(row)
            if not reconcile(rows, checks):
                return 2
        except (ValueError, OSError, KeyError, TypeError):
            return 2
        return 0
    with args.checkpoint.open("x", encoding="utf-8") as file:
        for event in stream(sys.stdin.buffer, checks, runner.DIAGNOSTIC_HINTS):
            line = json.dumps(event, sort_keys=True)
            file.write(line + "\n")
            file.flush()
            print(line, flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
