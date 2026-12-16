"""Project private Chromium Journeys reporting; never grant a native pass."""
import json
import os
from pathlib import Path
import re
import stat
import sys

LIMIT = 4 * 1024 * 1024
MAX_ERRORS = 32

class ReportLimit(ValueError):
    pass
FILE = "journeys/public-journeys.spec.ts"


def line(value):
    return value if type(value) is int and 0 < value <= 100_000 else None


def category(error):
    message = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", error.get("message", "")[:4096])
    if re.search(r"TimeoutError:|Test timeout of \d+ms exceeded", message):
        return "native-timeout"
    if re.search(r"invalid-reference-set|missing-reference-set|needs an independently approved reference", message):
        return "sequence-binding"
    if re.search(r"Error:\s*expect\(|AssertionError:|expect\([^\n]{1,200}\)\.", message):
        return "assertion"
    if re.search(r"(?:page|locator|browserContext)\.[a-zA-Z]+:", message):
        return "playwright-call"
    return "unclassified"


def read(root, run, attempt):
    if not all(re.fullmatch(r"[1-9][0-9]{0,19}", x) for x in (run, attempt)):
        raise ValueError
    path = root / ".artifacts/adjacent-native-chromium" / (run + "-" + attempt) / "journeys/results.private.json"
    if path.resolve() != path:
        raise ValueError
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.geteuid()  :
            raise ValueError
        if info.st_size > LIMIT:
            raise ReportLimit
        raw = stream.read(LIMIT + 1)
    if len(raw) > LIMIT or len(raw) != info.st_size:
        raise ValueError
    if not raw:
        return None
    report = json.loads(raw)
    if not isinstance(report, dict):
        raise ValueError
    return report


def contact_observation(stdout):
    prefix = "contact-retry-safe-first "
    if not isinstance(stdout, list) or len(stdout) > 256:
        return {"status": "unavailable"}
    candidates = []
    for chunk in stdout:
        if not isinstance(chunk, dict) or not isinstance(chunk.get("text"), str):
            continue
        text = chunk["text"]
        if len(text) > 8192:
            return {"status": "unavailable"}
        for raw in text.splitlines():
            if raw.startswith(prefix):
                candidates.append(raw[len(prefix):])
                if len(candidates) > 1:
                    return {"status": "ambiguous"}
    if not candidates:
        return {"status": "not-observed"}
    try:
        if len(candidates[0]) > 300:
            raise ValueError
        row = json.loads(candidates[0])
        if not isinstance(row, dict) or type(row.get("schemaVersion")) is not int or row["schemaVersion"] != 1:
            raise ValueError
        if row == {"schemaVersion": 1, "state": "unavailable"}:
            return {"status": "unavailable"}
        if set(row) != {"schemaVersion", "state", "online", "fixtureCalls", "firstContactStatus"}:
            raise ValueError
        if row["state"] not in {"none", "multiple", "service-error", "offline", "other"} or type(row["online"]) is not bool:
            raise ValueError
        calls, http = row["fixtureCalls"], row["firstContactStatus"]
        if type(calls) is not int or not 0 <= calls <= 9:
            raise ValueError
        if http is not None and (type(http) is not int or not 100 <= http <= 599):
            raise ValueError
        return {"status": "observed", "alertState": row["state"], "online": row["online"],
                "fixtureCalls": calls, "firstContactStatus": http}
    except (ValueError, TypeError, RecursionError):
        return {"status": "invalid"}


def project(root, report):
    allowed = {FILE, "e2e/" + FILE, str(root / "react-app/e2e" / FILE)}
    specs = []
    pending = list(report["suites"])
    seen = 0
    while pending:
        suite = pending.pop()
        seen += 1
        if seen > 64:
            raise ValueError
        specs.extend(suite.get("specs", []))
        pending.extend(suite.get("suites", []))
        if len(specs) > 1 or len(pending) > 64:
            raise ValueError
    entries = []
    counts = {"total": 0, "classified": 0, "unknown": 0, "omitted": 0}
    def collect(errors, data):
        if not isinstance(errors, list):
            raise ValueError
        for error in errors:
            counts["total"] += 1
            if len(entries) == MAX_ERRORS:
                counts["omitted"] += 1
                continue
            location = error.get("location") if isinstance(error, dict) else None
            source = location.get("file") if isinstance(location, dict) else None
            location = line(location.get("line")) if isinstance(source, str) and source in allowed else None
            reason = data.get("categoryOverride") or (category(error) if isinstance(error, dict) and isinstance(error.get("message", ""), str) else "unclassified")
            counts["unknown" if reason == "unclassified" else "classified"] += 1
            safe = {k: v for k, v in data.items() if k != "categoryOverride"}
            entries.append({**safe, "assertionLine": location, "category": reason})
    collect(report.get("errors", []), {"stage": "report-top-level"})
    missing_attempt_errors = 0
    contact_observations = []
    if specs:
        spec, = specs
        if spec["file"] not in allowed | {"public-journeys.spec.ts"} or spec["line"] != 157 or spec["title"] != "contact missing service fails visibly and retry sends exactly once":
            raise ValueError
        test, = spec["tests"]
        if test["projectName"] != "chromium":
            raise ValueError
        results = test["results"]
        if not 1 <= len(results) <= 4:
            raise ValueError
        for offset, result in enumerate(results):
            if type(result.get("retry")) is not int or result["retry"] != offset or result["status"] not in {"passed", "failed", "timedOut", "interrupted", "skipped"}:
                raise ValueError
            if result["status"] in {"failed", "timedOut", "interrupted"}:
                contact_observations.append({"retry": offset, **contact_observation(result.get("stdout", []))})
                errors = result.get("errors", [])
                if not errors:
                    missing_attempt_errors += 1
                collect(errors, {"stage": "case", "case": "contact-retry-390",
                    "engine": "chromium", "declarationLine": 157, "retry": offset,
                    "categoryOverride": {"timedOut": "native-timeout",
                    "interrupted": "interrupted"}.get(result["status"])})
    return {"stage": "report", "errors": entries,
            "firstCaseError": next((e for e in entries if e["stage"] == "case"), None),
            "counts": counts, "missingAttemptErrors": missing_attempt_errors,
            "contactObservations": contact_observations,
            "completeness": "partial" if counts["omitted"] or counts["unknown"] or missing_attempt_errors or not specs else "all-report-entries-projected",
            "followUp": "inspect-private-report-on-runner" if counts["unknown"] or counts["omitted"] or missing_attempt_errors else "compare-safe-errors-with-native-exit"}

def project_or_empty(root, report):
    return {"stage": "report", "category": "empty-report"} if report is None else project(root, report)


def main():
    try:
        root, run, attempt, code = sys.argv[1:]
        root = Path(root).resolve(strict=True)
        if not re.fullmatch(r"(?:0|[1-9][0-9]{0,2})", code) or int(code) > 255:
            raise ValueError
        try:
            result = project_or_empty(root, read(root, run, attempt))
        except ReportLimit:
            result = {"stage": "report", "category": "report-over-limit"}
        except FileNotFoundError:
            result = {"stage": "report", "category": "missing-report"}
        except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError, RecursionError):
            result = {"stage": "report", "category": "unusable-report"}
        if int(code) != 0 and result.get("counts", {}).get("total") == 0:
            result.update(completeness="partial", followUp="inspect-native-exit-and-line-log")
        if "completeness" not in result:
            result.update(completeness="unavailable", followUp="inspect-native-exit-and-line-log")
        print(json.dumps({"wrapperExit": int(code), **result}, sort_keys=True))
    except (OSError, ValueError):
        raise SystemExit(2) from None


if __name__ == "__main__":
    main()


