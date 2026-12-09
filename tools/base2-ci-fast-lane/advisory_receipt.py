"""Project bounded manual fast-lane evidence, never raw browser reports."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess

from matrix_receipt import PROJECTS, TITLES, command, expected, read_report

PHASES = ("source", "python", "django", "preflight", "node", "browser-setup", "browser")
OUTCOMES = {"success", "failure", "cancelled", "skipped"}
SHA = re.compile(r"[a-f0-9]{40}")
DIGEST = re.compile(r"sha256:[a-f0-9]{64}")
COUNTS = [{"lane": lane, "executedPassed": passed, "declaredSkipped": skipped}
          for lane, passed, skipped in (("workspace", 42, 18), ("media", 24, 12))]
KNOWN = {(f"{lane}-{index}", profile): title
         for lane in PROJECTS for index, title in enumerate(TITLES[lane], 1)
         for profile in PROJECTS[lane] if expected(lane)[title, profile] == "passed"}


def identity(env, git=command):
    source, base = (env.get(k, "") for k in ("EXPECTED_HEAD", "EXPECTED_BASE"))
    run, attempt = (env[k] for k in ("GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT"))
    if not re.fullmatch("[1-9][0-9]{0,19}", run) or not re.fullmatch("[1-9][0-9]{0,3}", attempt):
        raise ValueError("invalid attempt")
    blank = dict(source=None, tree=None, base=None, run=int(run), attempt=int(attempt))
    if not SHA.fullmatch(source) or not SHA.fullmatch(base) or source != env.get("GITHUB_SHA"):
        return blank
    try:
        if git("rev-parse", "HEAD") != source or git("rev-parse", "refs/remotes/origin/main") != base:
            return blank
        git("merge-base", "--is-ancestor", base, source)
        tree = git("rev-parse", "HEAD^{tree}")
        return dict(blank, source=source, base=base, tree=tree) if SHA.fullmatch(tree) else blank
    except (OSError, subprocess.SubprocessError):
        return blank


def first_failure(lane, report):
    planned, seen = expected(lane), set()
    first = None

    def walk(suite):
        nonlocal first
        for spec in suite.get("specs", []):
            if Path(spec["file"]).name != lane + "-release.spec.ts":
                raise ValueError("unexpected suite")
            for test in spec["tests"]:
                key = spec["title"], test["projectName"]
                if key not in planned or key in seen:
                    raise ValueError("unknown or duplicate case")
                seen.add(key)
                if first is None and planned[key] == "passed" and any(
                    r["status"] in {"failed", "timedOut", "interrupted"}
                    and type(r["workerIndex"]) is int and r["workerIndex"] >= 0 for r in test["results"]
                ):
                    first = {"caseId": f"{lane}-{list(TITLES[lane]).index(key[0]) + 1}",
                             "browserProfile": key[1]}
        for child in suite.get("suites", []):
            walk(child)

    for suite in report["suites"]:
        walk(suite)
    return first


def receipt(bound, states, projected, job):
    if len(states) != len(PHASES) or any(x not in OUTCOMES for x in states) or job not in OUTCOMES:
        raise ValueError("invalid phase status")
    output = {"schema": 1, "evidence": "advisory-not-a-release-verdict", **bound,
              "phases": dict(zip(PHASES, states, strict=True))}
    if job == "cancelled" or "cancelled" in states:
        return dict(output, result="interrupted", reason="interrupted")
    if not bound["source"] or states[0] != "success":
        return dict(output, result="failed", reason="source-validation")
    if any(x != "success" for x in states[1:6]):
        return dict(output, result="failed",
                    reason="cheap-preflight" if states[3] == "failure" else "setup-failed")
    if states[-1] == "success":
        digest = projected.get("artifactSha256")
        if (job == "success" and isinstance(digest, str) and DIGEST.fullmatch(digest)
                and projected.get("checks") == COUNTS
                and all(projected.get(k) == bound[k] for k in ("source", "tree", "run", "attempt"))):
            return dict(output, result="passed", artifactSha256=digest, checks=COUNTS)
        return dict(output, result="failed", reason="invalid-browser-evidence")
    if states[-1] == "failure":
        if projected == {"reason": "timeout"}:
            return dict(output, result="failed", reason="timeout")
        if projected == {"reason": "interrupted"}:
            return dict(output, result="interrupted", reason="interrupted")
        row = projected.get("firstFailure")
        if isinstance(row, dict):
            case, profile = row.get("caseId"), row.get("browserProfile")
            if isinstance(case, str) and isinstance(profile, str) and (case, profile) in KNOWN:
                return dict(output, result="failed", reason="browser-check-failed",
                            firstFailure={"caseId": case, "browserProfile": profile})
    return dict(output, result="failed", reason="browser-incomplete")


def read_projection(path):
    try:
        if not 0 < path.stat().st_size <= 4096:
            return {}
        value = read_report(path)
        return value if isinstance(value, dict) else {}
    except (ValueError, OSError, RecursionError):
        return {}


def write(path, row):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(row, stream, sort_keys=True, separators=(",", ":"))
        stream.write("\n")


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_subparsers(dest="mode", required=True)
    for name, inputs in (("failure", ("workspace", "media")), ("final", ("projection",))):
        child = mode.add_parser(name)
        child.add_argument("output", type=Path)
        for value in inputs:
            child.add_argument(value, type=Path)
    args = parser.parse_args()
    if args.mode == "failure":
        for lane in ("workspace", "media"):
            try:
                row = first_failure(lane, read_report(getattr(args, lane)))
            except (ValueError, OSError, TypeError, KeyError, AttributeError, RecursionError):
                continue
            if row:
                write(args.output, {"firstFailure": row})
                break
        return
    env = os.environ
    states = [env.get("PHASE_" + p.upper().replace("-", "_")) or "skipped" for p in PHASES]
    write(args.output, receipt(identity(env), states, read_projection(args.projection), env["CI_JOB_STATUS"]))


if __name__ == "__main__":
    main()
