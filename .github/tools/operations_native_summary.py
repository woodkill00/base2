#!/usr/bin/env python3
"""Publish only bounded, sanitized facts from the one hosted Operations case."""
import json
import pathlib
import sys

TITLE = "operations center is accessible responsive and visually stable"
PROJECT = "chromium-high-contrast"
SPEC = "operations-release.spec.ts"
LIMIT = 2 * 1024 * 1024


def error_category(message):
    s = message.lower()
    if "operations-center-chromium-high-contrast" in s:
        return "operations-center-still-comparison"
    if "operations-cancel" in s or "invalid-reference-set" in s or "sequence state or schedule changed" in s:
        return "operations-cancel-dialog-sequence"
    if "webdriver" in s or "browsertype" in s or "connect" in s and "browser" in s:
        return "browser-start-or-connect"
    if "webserver" in s or "err_connection_refused" in s:
        return "loopback-app-ready"
    if "timeout" in s or "timed out" in s:
        return "timeout"
    return "operations-native-assertion"


def summarize(value):
    rows = []
    def collect(suites, depth=0):
        if depth > 6 or not isinstance(suites, list):
            raise ValueError("invalid-suite-structure")
        for suite in suites:
            for spec in suite.get("specs", []):
                for test in spec.get("tests", []):
                    rows.append((spec, test))
            collect(suite.get("suites", []), depth + 1)
    collect(value["suites"])
    if len(rows) != 1:
        raise ValueError("wrong-case-count")
    spec, test = rows[0]
    if (spec["title"], pathlib.PurePosixPath(spec["file"]).name, test["projectName"]) != (TITLE, SPEC, PROJECT):
        raise ValueError("wrong-case-identity")
    result, = test["results"]
    errors = [error_category(x.get("message", "")[:32000]) for x in result.get("errors", [])]
    status = result["status"]
    if status not in {"passed", "failed", "timedOut", "interrupted", "skipped"}:
        raise ValueError("unknown-native-result")
    return {"stage":"operations-case","project":PROJECT,"status":status,
            "failureCategories":list(dict.fromkeys(errors)),
            "firstFailure":errors[0] if errors else None}


def main():
    try:
        p = pathlib.Path(sys.argv[1])
        if p.is_symlink():
            raise ValueError("symlink")
        with p.open("rb") as f:
            raw = f.read(LIMIT + 1)
        if not raw or len(raw) > LIMIT:
            raise ValueError("report-size")
        summary = summarize(json.loads(raw))
    except (OSError, ValueError, TypeError, AttributeError, KeyError, IndexError, RecursionError):
        summary = {"stage":"operations-case","status":"evidence-missing-or-invalid"}
    print(json.dumps(summary, separators=(",", ":")))
    return 0 if summary["status"] == "passed" and not summary["failureCategories"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
