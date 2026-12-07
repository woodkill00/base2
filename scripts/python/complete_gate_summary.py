"""Safe Markdown for a validated public complete-gate report."""
from collections import Counter
from datetime import datetime
import re

from scripts.python.run_complete_gate import SAFE_FAILURE_CAUSES, SAFE_FIRST_FAILURE_REASONS

CHECK_ID = re.compile(r"[a-z][a-z0-9-]{0,99}\Z")
SAFE_REASONS = {
    "completed", "recovered-after-retry", "timeout", "process-signal", "nonzero-exit",
    "dependency-did-not-pass", "required-tool-unavailable", "execution-evidence-missing",
    "gate-not-started", "process-launch-failed",
}
LABELS = {"failed": "Failed", "not_run": "Not run", "unavailable": "Unavailable",
          "unobserved": "Evidence missing"}
SAFE_TIME = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?Z\Z")


def elapsed(row):
    values = row.get("startedAt"), row.get("finishedAt")
    if not all(isinstance(v, str) and SAFE_TIME.fullmatch(v) for v in values):
        return "unknown"
    try:
        start, finish = (datetime.fromisoformat(v) for v in values)
        duration = (finish - start).total_seconds()
    except ValueError:
        return "unknown"
    return f"{duration:.3f}s" if duration >= 0 else "unknown"


def render_failure_summary(report):
    required = [r for r in report["checks"] if r["required"] is True]
    result = report["overallStatus"]
    result = result if result in {"passed", "failed", "incomplete"} else "unknown"
    counts = Counter(r["status"] for r in required)
    lines = ["### Complete gate", "",
             f"Verdict: **{result}**. Required checks passed: **{counts['passed']}/{len(required)}**.",
             "Source-bound stage details are retained in the complete-gate artifact.", ""]
    def first_failure(row):
        cause, reason = row.get("firstFailureCause"), row.get("firstFailureReason")
        if isinstance(cause, str) and cause in SAFE_FAILURE_CAUSES:
            return cause
        if isinstance(reason, str) and reason in SAFE_FIRST_FAILURE_REASONS:
            return reason
        return "-"

    problems = [r for r in required if r["status"] != "passed" or first_failure(r) != "-"]
    include_cause = any(first_failure(row) != "-" for row in problems)
    if problems:
        lines.extend(["| Check | Result | Reason | Exit | Attempts | Elapsed | Blocked by |"
                      + (" First failure evidence |" if include_cause else ""),
                      "| --- | --- | --- | ---: | ---: | ---: | --- |"
                      + (" --- |" if include_cause else "")])
    for row in problems:
        ident = row["id"]
        ident = ident if isinstance(ident, str) and CHECK_ID.fullmatch(ident) else "invalid-check-id"
        status, reason = row["status"], row.get("reason")
        reason = reason if isinstance(reason, str) and reason in SAFE_REASONS else "unclassified"
        code, tries = row.get("exitCode"), row.get("attempts")
        code = str(code) if type(code) is int and -255 <= code <= 255 else "-"
        tries = str(tries) if type(tries) is int and 0 <= tries <= 3 else "-"
        blocked = row.get("blockedBy", ())
        blocked = ", ".join(f"`{name}`" for name in blocked
                            if isinstance(name, str) and CHECK_ID.fullmatch(name)) or "-"
        wall = elapsed(row) if status == "failed" else "-"
        cause = first_failure(row)
        lines.append(f"| `{ident}` | {LABELS.get(status, 'Recovered' if status == 'passed' else 'Unknown')} | {reason} | {code} | {tries} | {wall} | {blocked} |"
                     + (f" {cause} |" if include_cause else ""))
    return "\n".join(lines) + "\n"
