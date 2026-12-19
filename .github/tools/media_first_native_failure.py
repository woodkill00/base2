"""Closed public projection of a hash-verified first Media gate log."""
from __future__ import annotations

import json
import re

CHECK = "media-library-visual-release"
CASES = {
    "media detail preserves safe preview usage and consequence context": "media-detail",
    "media picker is visually and keyboard contained in a real workflow": "media-picker",
    "media library is accessible responsive and visually reviewed": "media-library",
}
STATE = r"media-(?:library|picker|detail-(?:ready|pending|deleted|restored))"
PROJECT = r"chromium-(?:400-zoom|compact|desktop|high-contrast|light|rtl|landscape-touch|phone-dpr3|tablet|ultrawide|large-text|reduced-motion)"
TITLE = re.compile(rf"\[({PROJECT})\].*?media-release\.spec\.ts:[0-9]+(?::[0-9]+)?\s*[›»>]\s*(.+)")
SEQ = re.compile(rf"\bSequence ({STATE})(?:\s|:)")
ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
FIRST = re.compile(r"^=== attempt 1 (?:exit (-?[0-9]{1,3})|timeout after [0-9]+ seconds|process launch failed|media-native-launcher-[a-z-]+) ===$")
LATER = re.compile(r"^=== attempt (?:[2-9]|[1-9][0-9]+) ")
CAUSES = tuple((name,re.compile(pattern,re.I)) for name, pattern in (
    ("chromium-sandbox-unavailable", r"no usable sandbox|sandbox renderer unavailable|chromium-no-usable-sandbox|sandbox-renderer-unavailable"),
    ("chromium-namespace-denied", r"failed to move to new namespace|chromium-namespace-denied"),
    ("runner-reference-mismatch", r"sequence-reference-environment-mismatch"),
    ("reference-refused", r"needs an independently approved reference|invalid-reference-set|missing-reference-set|sequence state or schedule changed|review source tree"),
    ("pixel-mismatch", r"pixels \(ratio|different pixels|image comparison failed"),
    ("frontend-connection-refused", r"err_connection_refused|connect econnrefused"),
    ("playwright-timeout", r"test timeout of [0-9]+ms exceeded|TimeoutError:|page\.goto: Timeout"),
    ("browser-launch-failed", r"browserType\.launch(?:Server)?:|browserType\.connect:"),
    ("native-assertion", r"Error: expect\(|expect\(received\)"),
    ("native-error-unclassified", r"^(?:[A-Za-z]+)?Error:|^\s+(?:[A-Za-z]+)?Error:"),
))
LOG_BUDGET = 2 * 1024 * 1024
SIGNALS = {"SIGTERM", "SIGINT", "SIGKILL", "SIGABRT", "SIGSEGV", "SIGBUS", "SIGHUP"}


def native_result(line):
    if not line.startswith('{"key":"native-result","value":'):
        return None
    try:
        row = json.loads(line)
        value = row["value"]
        if set(row) != {"key", "value"} or set(value) != {"exit", "signal"}:
            return None
        code, signal = value["exit"], value["signal"]
        if signal is None and type(code) is int and 0 <= code <= 255:
            return code, None
        if code is None and isinstance(signal, str) and signal in SIGNALS:
            return None, signal
    except (ValueError, KeyError, TypeError, RecursionError):
        return None
    return None


def project(raw, *, source, tree, run, attempt):
    report = dict(schemaVersion=1, check=CHECK, sourceCommit=source, sourceTree=tree,
                  runId=run, runAttempt=attempt, checkAttempt=1, wrapperExit=None,
                  nativeExit=None, nativeSignal=None, caseId=None, browserProject=None,
                  cause="first-native-cause-unavailable")
    if not isinstance(raw, bytes) or not 0 < len(raw) <= LOG_BUDGET:
        return report
    first = None
    native = []
    context = (None, None)
    for physical in raw.decode(errors="replace").splitlines():
        if len(physical) > 16384:
            continue
        line = ANSI.sub("", physical).strip()
        if first is None:
            first = FIRST.fullmatch(line)
            if first and first[1] is not None:
                report["wrapperExit"] = int(first[1])
            continue
        if LATER.match(line):
            break
        outcome = native_result(line)
        if outcome is not None:
            native.append(outcome)
        if report["cause"] != "first-native-cause-unavailable":
            continue
        match = TITLE.search(line)
        if match:
            project_name, title = match.groups()
            found = next((token for name, token in CASES.items()
                          if title == name or title.startswith(name + " (")), None)
            context = (found, project_name if found else None)
        cause = next((name for name, pattern in CAUSES if pattern.search(line)), None)
        if cause:
            state = SEQ.search(line)
            report.update(cause=cause, caseId=state[1] if state else context[0], browserProject=context[1])
    if len(native) == 1:
        report["nativeExit"], report["nativeSignal"] = native[0]
    return report


def publish_before_artifact(receipt, persist, emit=print):
    if receipt is not None:
        emit("media-first-native-failure " + json.dumps(receipt, sort_keys=True, ensure_ascii=True),
             flush=True)
    return persist()
