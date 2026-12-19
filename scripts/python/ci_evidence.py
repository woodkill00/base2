"""Safe, read-only GitHub Actions evidence inventory and optional job receipt."""
import argparse
import datetime as dt
import json
import os
from pathlib import Path
import re
import subprocess
from urllib.parse import urlencode

if __package__:
    from .pr_ci_diagnostics import api, EvidenceUnavailable, status
else:
    from pr_ci_diagnostics import api, EvidenceUnavailable, status

ROOT = Path(__file__).resolve().parents[2]
REGISTRY = ROOT / "scripts/config/ci-evidence.json"
SAFE_REPO = re.compile(r"[a-zA-Z0-9_.-]{1,100}/[a-zA-Z0-9_.-]{1,100}\Z")
SHA = re.compile(r"[a-f0-9]{40}\Z")
KEY = re.compile(r"[A-Za-z0-9_-]{1,100}\Z")
RECEIPT = re.compile(r"^ci-evidence-job-([1-9][0-9]*)-([1-9][0-9]*)-([A-Za-z0-9_-]+)-([0-9]+)$")
EVENTS = {"pull_request", "push", "schedule", "workflow_dispatch", "workflow_run"}
POLICY_REASONS = {"live-target-not-enabled", "pull-request-hermetic", "live-target-invalid", "approved-live-target"}


def uint(value):
    if type(value) is int and value > 0:
        return value
    if isinstance(value, str) and re.fullmatch(r"[1-9][0-9]{0,19}", value):
        return int(value)
    raise ValueError("invalid positive identifier")


def registry():
    return json.loads(REGISTRY.read_text())


def bounded(value, allowed):
    return value if isinstance(value, str) and value in allowed else None


def collect(repo, run, attempt, rules, jobs, artifacts):
    rid, latest = uint(run["id"]), uint(run["run_attempt"])
    if not SAFE_REPO.fullmatch(repo) or not SHA.fullmatch(run["head_sha"]) or not 1 <= attempt <= latest:
        raise ValueError("invalid run identity")
    event = bounded(run.get("event"), EVENTS)
    expected = rules.get("uploads", {})
    patterns = {stage: re.compile(value) for stage, value in rules.get("uploadPatterns", {}).items()}
    failure_only = set(rules.get("failureOnlyUploads", []))
    known_steps = set(rules.get("steps", []))
    urls = f"https://github.com/{repo}/actions/runs/{rid}"
    rows, stored = [], []
    current_receipts = []
    for art in artifacts or []:
        aid = uint(art["id"])
        name = art.get("name")
        key = RECEIPT.fullmatch(name) if isinstance(name, str) else None
        if key and int(key[1]) == rid and int(key[2]) == attempt:
            current_receipts.append(aid)
            origin = attempt
        else:
            # Named reports were historically run-scoped. Never infer their producer attempt.
            origin = None
        if key or name in expected.values() or (isinstance(name, str) and
                                                 any(p.fullmatch(name) for p in patterns.values())):
            stored.append({"id": aid, "declaredAttempt": origin,
                           "state": "expired" if art.get("expired") else "retained" if origin else "origin-unverified",
                           "url": f"{urls}/artifacts/{aid}"})
    for job in jobs or []:
        jid = uint(job["id"])
        checks = []
        for step in job.get("steps") or []:
            number = uint(step["number"])
            name = bounded(step.get("name"), known_steps)
            outcome = status(step)
            item = {"step": number, "state": outcome, "url": f"{urls}/job/{jid}#step:{number}:1"}
            if name:
                item["name"] = name
            if rules["name"] == "ci-chaos" and name == "Print guidance":
                item["checkExecution"] = "placeholder-no-chaos-executed"
            if name == "Perf smoke" and outcome == "skipped":
                item["reason"] = "live-probe-not-executed"
            if name in expected or name in patterns:
                target, pattern = expected.get(name), patterns.get(name)
                found = [a for a in artifacts or [] if isinstance(a.get("name"), str) and
                         (a["name"] == target or (pattern and pattern.fullmatch(a["name"])))]
                cap = (("missing" if name in failure_only and status(job) == "failure" else "producer-not-executed")
                       if outcome == "skipped" else "unavailable" if artifacts is None else (
                    "expired" if found and all(a.get("expired") for a in found) else
                    "origin-unverified" if found else "missing"))
                item["evidence"] = cap
            checks.append(item)
        rows.append({"jobId": jid, "state": status(job), "steps": checks,
                     "execution": "started" if checks else "no-steps-observed", "url": f"{urls}/job/{jid}"})
    observed_uploads = sum(s.get("name") == "Retain job evidence receipt" and s["state"] == "success"
                           for row in rows for s in row["steps"])
    active_receipts = sum(a["id"] in current_receipts and a["state"] == "retained" for a in stored)
    missing = sum(s.get("evidence") == "missing" for row in rows for s in row["steps"])
    attempted = sum(row["execution"] == "started" for row in rows)
    report = {"workflow": rules["name"], "event": event, "runId": rid, "runAttempt": attempt,
              "headSha": run["head_sha"], "sourceState": status(run) if attempt == latest else "historical-attempt",
              "jobsState": "unavailable" if jobs is None else "observed" if jobs else "no-jobs-observed",
              "artifactState": "unavailable" if artifacts is None else "observed",
              "jobs": rows, "artifacts": stored,
              "receiptCoverage": {"jobsWithSteps": attempted, "successfulReceiptSteps": observed_uploads,
                                  "retainedAttemptNamedReceipts": active_receipts, "missingExpectedArtifacts": missing,
                                  "status": "unavailable" if artifacts is None or jobs is None else
                                  "not-applicable" if not attempted else "gap"
                                  if (observed_uploads < attempted or active_receipts < observed_uploads or missing)
                                  else "checked"}}
    if rules.get("composeStartupInJobReceipt"):
        report["composeStartup"] = {
            "scope": "exact-job-receipt-artifact",
            "status": "unavailable" if artifacts is None else
                      "indexed" if active_receipts else "missing-evidence",
            "artifactIds": [a["id"] for a in stored if a["id"] in current_receipts and a["state"] == "retained"],
            "contentsVerified": False,
        }
    return report


def retrieve(repo, rid, attempt, *, fetch=None):
    fetch = fetch or api
    run = fetch(repo, f"actions/runs/{rid}")
    if uint(run["id"]) != rid:
        raise ValueError("run identity mismatch")
    path = run["path"].split("@", 1)[0]
    rules = registry().get(path)
    if rules is None:
        raise ValueError("workflow is unregistered")
    selected = attempt or uint(run["run_attempt"])
    try:
        jobs = fetch(repo, f"actions/runs/{rid}/attempts/{selected}/jobs?per_page=100", "jobs")
    except EvidenceUnavailable:
        jobs = None
    try:
        artifacts = fetch(repo, f"actions/runs/{rid}/artifacts?per_page=100", "artifacts")
    except EvidenceUnavailable:
        artifacts = None
    return collect(repo, run, selected, rules, jobs, artifacts)


def expected_pr(repo, pr_id):
    pr = api(repo, f"pulls/{pr_id}")
    head = pr["head"]["sha"]
    if not SHA.fullmatch(head) or uint(pr["number"]) != pr_id:
        raise ValueError("invalid PR identity")
    query = urlencode({"event": "pull_request", "head_sha": head, "per_page": 100})
    runs = api(repo, f"actions/runs?{query}", "workflow_runs")
    exact = [r for r in runs if r.get("head_sha") == head and
             any(p.get("number") == pr_id for p in (r.get("pull_requests") or []))]
    results = {}
    for path, rules in registry().items():
        if not rules.get("expectPr"):
            continue
        observed = sorted((uint(r["id"]) for r in exact if r["path"].split("@", 1)[0] == path), reverse=True)
        results[rules["name"]] = {"state": "observed" if observed else "not-observed",
                                  "runIds": observed}
    return {"pr": pr_id, "headSha": head, "workflows": results}


def write(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".pending")
    tmp.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
    os.replace(tmp, path)


def validated_stage(path, expected_stage):
    if not KEY.fullmatch(expected_stage or "") or path.stat().st_size > 4096:
        raise ValueError("invalid stage evidence identity or size")
    raw = json.loads(path.read_text())
    if not isinstance(raw, dict) or set(raw) != {"stage", "exitCode", "outcome"} or raw["stage"] != expected_stage:
        raise ValueError("invalid stage evidence fields")
    code, outcome = raw["exitCode"], raw["outcome"]
    if type(code) is not int or not 0 <= code <= 255:
        raise ValueError("invalid stage exit status")
    if (outcome == "success" and code == 0 or outcome == "failure" and code != 0
            or outcome == "command-timeout" and code == 124):
        return raw
    raise ValueError("mismatched stage exit and outcome")


COMPOSE_ACTIONS = {
    "start": "compose-up-build",
    "initial-cleanup": "compose-down-before-test",
    "retry-cleanup": "compose-down-before-retry",
    "final-cleanup": "compose-down-after-test",
}
COMPOSE_CATEGORIES = {
    "registry-quota", "upstream-timeout", "image-unavailable", "dns-unavailable",
    "docker-unavailable", "unclassified",
}


def compose_history(path, source, run, attempt, *, tree=None):
    if path.is_symlink():
        return {"status": "invalid-evidence"}
    if not path.is_file():
        return {"status": "missing-evidence"}
    try:
        if path.stat().st_size > 16384:
            raise ValueError("size")
        records = [json.loads(line) for line in path.read_text().splitlines()]
        if not 1 <= len(records) <= 13:
            raise ValueError("count")
        seen = set()
        previous = None
        for row in records:
            if set(row) != {"schemaVersion", "source", "tree", "run", "attempt", "operation",
                            "commandId", "composeAttempt", "startedAt", "finishedAt",
                            "exitCode", "outcome", "category"}:
                raise ValueError("fields")
            if (row["schemaVersion"], row["source"], row["run"], row["attempt"]) != (1, source, run, attempt):
                raise ValueError("identity")
            op, ordinal = row["operation"], row["composeAttempt"]
            if row["commandId"] != COMPOSE_ACTIONS[op] or (
                ordinal is not None and (type(ordinal) is not int or not 1 <= ordinal <= 6)
            ) or (ordinal is None and op != "final-cleanup"):
                raise ValueError("operation")
            if not SHA.fullmatch(row["tree"]) or row["tree"] != records[0]["tree"] or (
                tree is not None and row["tree"] != tree
            ):
                raise ValueError("tree")
            start = dt.datetime.fromisoformat(row["startedAt"])
            end = dt.datetime.fromisoformat(row["finishedAt"])
            if (start.utcoffset() != dt.timedelta(0) or end.utcoffset() != dt.timedelta(0)
                    or end < start or previous and start < previous or (op, ordinal) in seen):
                raise ValueError("timing")
            code = row["exitCode"]
            if (type(code) is not int or not 0 <= code <= 255
                    or row["outcome"] != ("success" if code == 0 else "failure")
                    or row["category"] not in ({"completed"} if code == 0 else COMPOSE_CATEGORIES)):
                raise ValueError("outcome")
            seen.add((op, ordinal))
            previous = end
        starts = [r["composeAttempt"] for r in records if r["operation"] == "start"]
        initial_failure = any(r["operation"] == "initial-cleanup" and r["exitCode"] != 0 for r in records)
        if initial_failure and starts:
            raise ValueError("start after failed initial cleanup")
        start_state = "recorded" if starts else ("blocked-by-initial-cleanup" if initial_failure else "missing-evidence")
        return {
            "status": "recorded",
            "startEvidence": start_state,
            "observedStartupAttempts": starts,
            "finalCleanupRecorded": any(r["operation"] == "final-cleanup" for r in records),
            "operations": records,
        }
    except (OSError, ValueError, TypeError, KeyError):
        return {"status": "invalid-evidence"}


def receipt(output, stage_file=None, expected_stage=None, compose_file=None):
    e = os.environ
    state = bounded(e.get("CI_JOB_STATUS"), {"success", "failure", "cancelled"})
    if not KEY.fullmatch(e["GITHUB_JOB"]) or not SHA.fullmatch(e["GITHUB_SHA"]) or not state:
        raise ValueError("invalid job receipt metadata")
    payload = {"schemaVersion": 1, "runId": uint(e["GITHUB_RUN_ID"]), "runAttempt": uint(e["GITHUB_RUN_ATTEMPT"]),
               "sha": e["GITHUB_SHA"], "jobKey": e["GITHUB_JOB"], "jobStateBeforeReceipt": state,
               "capturedAt": dt.datetime.now(dt.timezone.utc).isoformat()}
    # Only the explicit policy step may supply this optional known reason.
    reason = bounded(e.get("CI_PROBE_REASON"), POLICY_REASONS)
    if reason:
        payload["probeReason"] = reason
    if stage_file and stage_file.is_file():
        payload["stages"] = [validated_stage(stage_file, expected_stage)]
    if compose_file is not None:
        if compose_file.is_file() and not compose_file.is_symlink():
            try:
                tree = subprocess.check_output(
                    ["git", "-C", str(ROOT), "rev-parse", f"{e['GITHUB_SHA']}^{{tree}}"],
                    stderr=subprocess.DEVNULL, timeout=5, text=True,
                ).strip()
                if not SHA.fullmatch(tree):
                    raise ValueError("unbound tree")
            except (OSError, ValueError, subprocess.SubprocessError):
                payload["composeStartup"] = {"status": "unavailable"}
            else:
                payload["composeStartup"] = compose_history(
                    compose_file, e["GITHUB_SHA"], uint(e["GITHUB_RUN_ID"]), uint(e["GITHUB_RUN_ATTEMPT"]), tree=tree
                )
        else:
            payload["composeStartup"] = compose_history(
                compose_file, e["GITHUB_SHA"], uint(e["GITHUB_RUN_ID"]), uint(e["GITHUB_RUN_ATTEMPT"])
            )
    write(output, payload)


def print_result(result):
    state = result.get("receiptCoverage", {}).get("status", result.get("status", "observed"))
    print(f"Base2 CI evidence: {state}. See diagnostic artifact for classified steps and links.")
    if "sourceState" in result:
        print(f"GitHub result: {result['sourceState']}; jobs: {result['jobsState']}; artifact inventory: {result['artifactState']}.")
        rows = [s for j in result["jobs"] for s in j["steps"]
                if s["state"] in {"failure", "timed_out", "startup_failure", "cancelled"}
                or s.get("evidence") == "missing"]
        for step in rows[:12]:
            print(f"- [Step {step['step']}]({step['url']}): {step['state']}; evidence {step.get('evidence','see job')}.")
        if len(rows) > 12:
            print(f"- {len(rows)-12} additional affected steps in the artifact.")


def main():
    p = argparse.ArgumentParser()
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--run", type=int)
    mode.add_argument("--expect-pr", type=int)
    mode.add_argument("--receipt", action="store_true")
    p.add_argument("--repo")
    p.add_argument("--attempt", type=int)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--stage-file", type=Path)
    p.add_argument("--stage-id")
    p.add_argument("--compose-stage-file", type=Path)
    a = p.parse_args()
    try:
        if a.receipt:
            receipt(a.output, a.stage_file, a.stage_id, a.compose_stage_file)
            return
        if not SAFE_REPO.fullmatch(a.repo or ""):
            raise ValueError("invalid repository")
        result = retrieve(a.repo, a.run, a.attempt) if a.run else expected_pr(a.repo, a.expect_pr)
        write(a.output, result)
        print_result(result)
    except (EvidenceUnavailable, ValueError, KeyError, TypeError, OSError):
        if not a.receipt:
            write(a.output, {"status": "unavailable", "reason": "invalid-or-unavailable-github-metadata"})
        raise SystemExit("CI evidence unavailable or invalid; no successful evidence inferred") from None


if __name__ == "__main__":
    main()
