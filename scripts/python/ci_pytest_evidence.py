"""Publish bounded pytest case outcomes, not XML messages, fixture data or logs."""
import argparse
import json
from pathlib import Path
import re
import xml.etree.ElementTree as ET

SAFE = re.compile(r"[A-Za-z_][A-Za-z0-9_.]{0,143}\Z")
SUITE = re.compile(r"[a-z][a-z0-9-]{0,49}\Z")
LIMIT = 16 * 1024 * 1024


def summarize(path):
    if not path.is_file():
        return {"state": "missing"}
    raw = path.read_bytes() if path.stat().st_size <= LIMIT else b""
    if not raw or b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():
        return {"state": "invalid"}
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        return {"state": "invalid"}
    if root.tag not in {"testsuite","testsuites"}:
        return {"state": "invalid"}
    counts = {"passed": 0, "failed": 0, "error": 0, "skipped": 0}
    failures = []
    for case in root.iter("testcase"):
        if case.find("error") is not None:
            state = "error"
        elif case.find("failure") is not None:
            state = "failed"
        elif case.find("skipped") is not None:
            state = "skipped"
        else:
            state = "passed"
        counts[state] += 1
        if state not in {"error","failed"} or len(failures) >= 250:
            continue
        name = (case.get("name") or "").split("[",1)[0]
        parent = case.get("classname") or ""
        failures.append({"state": state, "ordinal": sum(counts.values()),
                         "test": name if SAFE.fullmatch(name) else None,
                         "suite": parent if SAFE.fullmatch(parent) else None})
    return {"state":"retained","counts":counts,"failedCases":failures,
            "unlistedFailures":counts["error"]+counts["failed"]-len(failures)}


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--output",type=Path,required=True)
    p.add_argument("suites", nargs="+")
    a=p.parse_args()
    suites={}
    for pair in a.suites:
        suit, sep, file=pair.partition("=")
        if not sep or not SUITE.fullmatch(suit) or suit in suites:
            p.error("invalid suite selector")
        suites[suit]=summarize(Path(file))
    a.output.write_text(json.dumps({"schemaVersion":1,"suites":suites},indent=2,sort_keys=True)+"\n")
    print("BASE2_PYTEST_EVIDENCE", " ".join(f"{k}={v['state']}" for k,v in suites.items()))


if __name__=="__main__":
    main()
