"""Read-only, metadata-only GitHub Actions diagnostics for Base2 CI."""

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlencode

PILOT_NAME = "Site Wizard disposable pilot"
PILOT_PATH = ".github/workflows/site-wizard-pilot.yml"
PILOT_BRANCH = "126-site-owner-lifecycle"

WORKFLOWS = {
    ".github/workflows/ci-backend.yml": "CI (backend)",
    ".github/workflows/ci-contract.yml": "CI (contract)",
    ".github/workflows/ci-e2e.yml": "CI (e2e)",
    ".github/workflows/ci-frontend.yml": "CI (frontend)",
    ".github/workflows/ci-perf-smoke.yml": "CI (perf-smoke)",
    ".github/workflows/ci-repo-guards.yml": "CI (repo guards)",
    ".github/workflows/ci-smoke.yml": "CI (smoke)",
    ".github/workflows/option1-guard.yml": "Option1 Guard",
    ".github/workflows/security.yml": "security",
    PILOT_PATH: PILOT_NAME,
    ".github/workflows/sync-config.yml": "Sync Environment Configuration",
}
OPT_IN_PR_WORKFLOWS = {
    ".github/workflows/ci-complete-gate.yml": "CI (opt-in complete gate)",
    ".github/workflows/ci-visual-review.yml": "CI (opt-in native visual review)",
}
PATH_FILTERED_WORKFLOWS = {
    ".github/workflows/api-image-reuse-shadow.yml": "API image reuse shadow",
    ".github/workflows/frontend-build-reuse-shadow.yml": "Frontend build reuse shadow",
    ".github/workflows/release-process-contract.yml": "Release process contract",
}
PR_WORKFLOWS = WORKFLOWS | OPT_IN_PR_WORKFLOWS | PATH_FILTERED_WORKFLOWS
MANUAL_WORKFLOWS = {
    ".github/workflows/ci-chaos.yml": "ci-chaos",
    ".github/workflows/ci-load.yml": "ci-load",
}
RUN_EVENTS = {"pull_request", "push", "schedule", "workflow_dispatch"}
BROKEN_STEPS = {"failure", "timed_out", "startup_failure", "action_required"}
NEXT_ACTION = {
    "failure": "Read the first failing step and its original output; check downstream skipped steps separately.",
    "timed_out": "Read the last completed and active steps before the timeout; check setup, waiting, and runner limits.",
    "cancelled": "Check whether a newer run superseded this one or a person canceled it; do not infer a test failure.",
    "startup_failure": "Inspect workflow configuration, Actions permissions, and runner or service startup.",
    "action_required": "Inspect the original check for an approval or other required action.",
    "stale": "This run is stale; inspect the current revision separately.",
}
RESULTS = {"success", "failure", "cancelled", "timed_out", "skipped", "neutral",
           "action_required", "stale", "startup_failure", "completed",
           "requested", "queued", "in_progress", "waiting", "pending"}


class EvidenceUnavailable(Exception):
    """GitHub could not provide the requested metadata."""


def status(item):
    value = item.get("conclusion") or item.get("status")
    return value if value in RESULTS else "unknown"


def api(repo, path, key=None):
    args = ["gh", "api", "--hostname", "github.com"]
    if key is not None:
        args.append("--paginate")
    try:
        result = subprocess.run(args + [f"repos/{repo}/{path}"],
                                capture_output=True, text=True, check=True, timeout=60)
        if key is None:
            return json.loads(result.stdout)
        decoder = json.JSONDecoder()
        tail = result.stdout.strip()
        entries = []
        while tail:
            page, end = decoder.raw_decode(tail)
            entries.extend(page[key] if key else page)
            tail = tail[end:].lstrip()
        return entries
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        # Never echo arbitrary API errors, headers, or credentials.
        raise EvidenceUnavailable from None


def matches(run, pr, allow_branch_fallback=True):
    head = pr["head"]
    if run.get("event") != "pull_request" or run.get("head_sha") != head["sha"]:
        return False
    associations = run.get("pull_requests") or []
    if associations:
        return any(p.get("number") == pr["number"] for p in associations)
    head_repo = (head.get("repo") or {}).get("full_name")
    return bool(allow_branch_fallback and head_repo and run.get("head_branch") == head["ref"]
                and (run.get("head_repository") or {}).get("full_name") == head_repo)


def run_report(repo, run, all_attempts=False, requested_attempt=None):
    ident = int(run["id"])
    latest = int(run["run_attempt"])
    root = f"https://github.com/{repo}/actions/runs/{ident}"
    sha = run["head_sha"]
    if not re.fullmatch(r"[0-9a-f]{40}", sha) or ident < 1 or latest < 1:
        raise ValueError("invalid run identity")
    if requested_attempt is not None and not 1 <= requested_attempt <= latest:
        raise ValueError("unknown run attempt")
    selected = latest if requested_attempt is None else requested_attempt
    report = {"id": ident, "url": root, "workflow_head_sha": sha,
              "latest_attempt": latest,
              "state": status(run) if selected == latest else "historical_attempt", "attempts": [],
              "evidence_incomplete": False, "artifact_scope": "run, not attempt"}
    for number in range(1 if all_attempts else selected, selected + 1):
        attempt = {"number": number, "url": f"{root}/attempts/{number}", "jobs": None}
        try:
            jobs = api(repo, f"actions/runs/{ident}/attempts/{number}/jobs?per_page=100", "jobs")
            attempt["jobs"] = []
            for job in jobs:
                jid = int(job["id"])
                if jid < 1:
                    raise ValueError("invalid job ID")
                attempt["jobs"].append({
                    "id": jid, "result": status(job), "url": f"{root}/job/{jid}",
                    "steps": [{"number": int(s["number"]), "result": status(s)}
                              for s in job.get("steps") or [] if status(s) != "success"],
                })
            if not jobs or any(j["result"] == "unknown" for j in attempt["jobs"]):
                report["evidence_incomplete"] = True
        except EvidenceUnavailable:
            report["evidence_incomplete"] = True
        report["attempts"].append(attempt)
    try:
        artifacts = api(repo, f"actions/runs/{ident}/artifacts?per_page=100", "artifacts")
        report["artifacts"] = [{"id": int(a["id"]), "expired": bool(a["expired"]),
                                "url": f"{root}/artifacts/{int(a['id'])}"}
                               for a in artifacts]
    except EvidenceUnavailable:
        report["artifacts"] = None
        report["evidence_incomplete"] = True
    return report


def single_run_report(repo, ident, attempt=None):
    if ident < 1:
        raise ValueError("invalid run ID")
    run = api(repo, f"actions/runs/{ident}")
    workflow = (PR_WORKFLOWS | MANUAL_WORKFLOWS).get(run["path"].split("@", 1)[0])
    if not workflow or int(run["id"]) != ident or run.get("event") not in RUN_EVENTS:
        raise ValueError("run is outside the registered Base2 CI workflows")
    return {"repository": repo, "run_event": run["event"], "workflows": {
        workflow: run_report(repo, run, all_attempts=attempt is None, requested_attempt=attempt)}}


def pilot_required(repo, pr):
    head, base = pr["head"], pr.get("base") or {}
    return bool(pr.get("draft") is True and head.get("ref") == PILOT_BRANCH
                and (head.get("repo") or {}).get("full_name") == repo
                and base.get("ref") == "main")


def required_workflows(include_pilot):
    return {path: name for path, name in WORKFLOWS.items() if include_pilot or path != PILOT_PATH}


def pr_report(repo, number):
    pr = api(repo, f"pulls/{number}")
    sha = pr["head"]["sha"]
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError("invalid PR head")
    records = api(repo, f"actions/runs?event=pull_request&head_sha={sha}&per_page=100",
                  "workflow_runs")
    include_pilot = pilot_required(repo, pr)
    required = required_workflows(include_pilot)
    scope = {path: name for path, name in PR_WORKFLOWS.items()
             if include_pilot or path != PILOT_PATH}
    by_path = {path: [] for path in scope}
    allow_fallback = False
    branch_association_unverified = False
    if any(r["path"].split("@", 1)[0] in scope and not r.get("pull_requests") and matches(r, pr)
           for r in records):
        # GitHub can omit pull_requests (notably for fork runs). A branch can
        # have more than one PR at the same SHA. Never guess between them.
        head = pr["head"]
        owner = head["repo"]["full_name"].split("/", 1)[0]
        query = urlencode({"state": "all", "head": f"{owner}:{head['ref']}", "per_page": 100})
        try:
            candidates = api(repo, f"pulls?{query}", "")
            current_candidates = {
                p["number"] for p in candidates if p["head"]["sha"] == sha
                and p["head"]["ref"] == head["ref"]
                and (p["head"].get("repo") or {}).get("full_name") == head["repo"]["full_name"]
            }
            allow_fallback = current_candidates == {number}
        except EvidenceUnavailable:
            pass
        branch_association_unverified = not allow_fallback
    for run in records:
        path = run["path"].split("@", 1)[0]
        if (path in by_path and matches(run, pr, allow_branch_fallback=allow_fallback)
                and (path not in OPT_IN_PR_WORKFLOWS or run.get("conclusion") != "skipped")):
            by_path[path].append(run)
    workflows = {}
    for path, name in scope.items():
        runs = sorted(by_path[path], key=lambda r: r["id"], reverse=True)
        if not runs:
            if path in required:
                workflows[name] = {"state": "not_observed"}
            continue
        workflows[name] = run_report(repo, runs[0], all_attempts=True)
        workflows[name]["older_run_ids"] = [r["id"] for r in runs[1:]]
    # Refetch so a push made while gathering evidence cannot appear as current.
    current = api(repo, f"pulls/{number}")
    stale = current["head"]["sha"] != sha or pilot_required(repo, current) != include_pilot
    query_capped = len(records) >= 1000
    states = [w["state"] for w in workflows.values()]
    if stale or query_capped or branch_association_unverified or any(
        w.get("evidence_incomplete") for w in workflows.values()
    ):
        verdict = "incomplete"
    elif any(s in {"failure", "timed_out", "cancelled", "action_required",
                   "startup_failure", "stale"} for s in states):
        verdict = "non_green"
    elif all(s == "success" for s in states):
        verdict = "all_observed_workflows_succeeded"
    else:
        verdict = "incomplete"
    return {"repository": repo, "pr": number, "pr_head_sha": sha, "stale_head": stale,
            "query_capped": query_capped, "branch_association_unverified": branch_association_unverified,
            "state": verdict, "pilot_required": include_pilot, "workflows": workflows}


def render(report):
    repo = report["repository"]
    lines = ["# Base2 CI diagnostics", "",
             "Job links open the original named jobs, steps and logs. No raw output is copied.", ""]
    if "pr" in report:
        lines.extend([f"PR #{report['pr']} · head `{report['pr_head_sha']}` · **{report['state']}**",
                      "A PR workflow may check out a synthetic merge commit; inspect its checkout log.", ""])
        if report["stale_head"]:
            lines.extend(["**The PR head changed during collection. Do not use this as current evidence.**", ""])
        if report["branch_association_unverified"]:
            lines.extend(["**Some runs lack a verified PR association and were omitted.**", ""])
        if report["query_capped"]:
            lines.extend(["**The GitHub run search hit its result ceiling; coverage is incomplete.**", ""])
    if "run_event" in report:
        lines.extend([f"Run trigger: `{report['run_event']}`.", ""])
    for name, w in report["workflows"].items():
        if "url" not in w:
            lines.append(f"- **{name}**: not observed for this revision (not a pass).")
            continue
        lines.extend([f"### {name}: {w['state']}",
                      f"[Run {w['id']}]({w['url']}) · observed head `{w['workflow_head_sha']}`", ""])
        if w["state"] in NEXT_ACTION:
            lines.extend([NEXT_ACTION[w["state"]], ""])
        for a in w["attempts"]:
            lines.append(f"- [Attempt {a['number']}]({a['url']})")
            if a["jobs"] is None:
                lines.append("  - Job metadata unavailable; inspect the original run.")
            elif not a["jobs"]:
                lines.append("  - No runner evidence was published for this attempt; inspect the original "
                             "check for configuration, approvals, or startup. It is not test evidence.")
            for j in a["jobs"] or []:
                steps = []
                for step in j["steps"]:
                    number, outcome = step["number"], step["result"]
                    label = f"step {number}: {outcome}"
                    if number > 0 and outcome in BROKEN_STEPS:
                        label = f"[{label}]({j['url']}#step:{number}:1)"
                    steps.append(label)
                lines.append(f"  - [Job {j['id']}]({j['url']}): {j['result']}"
                             + (" (" + ", ".join(steps) + ")" if steps else ""))
        if w.get("older_run_ids"):
            lines.append("- Older runs (not current): " + ", ".join(
                f"[{i}](https://github.com/{repo}/actions/runs/{i})" for i in w["older_run_ids"]))
        if w["artifacts"] is None:
            lines.append("- Artifact metadata unavailable.")
        elif not w["artifacts"]:
            lines.append("- No uploaded artifacts were reported. Check original runner output.")
        else:
            lines.append("- Artifacts are listed by run, not verified to a specific attempt:")
            for artifact in w["artifacts"]:
                a = artifact
                lines.append(f"  - [Artifact {a['id']}]({a['url']})"
                             + (" (expired)" if a["expired"] else ""))
        lines.append("")
    lines.extend(["Treat skipped steps as unexecuted, not as passes or additional root failures.",
                  "Inspect the original attempt before retrying; missing evidence is not a reason to loop.", ""])
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default="woodkill00/base2")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--pr", type=int)
    mode.add_argument("--run", type=int, help="Inspect a registered Base2 CI run ID")
    parser.add_argument("--attempt", type=int, help="With --run, inspect just this attempt")
    mode.add_argument("--event", type=Path, help="Trusted GitHub workflow_run event")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--artifact-dir", type=Path)
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", args.repo):
        parser.error("--repo must be OWNER/REPO")
    if args.attempt is not None and (args.run is None or args.attempt < 1):
        parser.error("--attempt requires --run and a positive number")
    try:
        if args.run is not None:
            report = single_run_report(args.repo, args.run, args.attempt)
        elif args.event:
            event = json.loads(args.event.read_text(encoding="utf-8"))
            run = event["workflow_run"]
            path = run["path"].split("@", 1)[0]
            if (event["repository"]["full_name"] != args.repo or run["event"] != "pull_request"
                    or run["status"] != "completed" or path not in PR_WORKFLOWS):
                parser.error("event does not identify a registered completed PR run")
            report = {"repository": args.repo, "workflows": {
                PR_WORKFLOWS[path]: run_report(args.repo, run)}}
        else:
            if args.pr < 1:
                parser.error("--pr must be positive")
            report = pr_report(args.repo, args.pr)
        formatted = render(report)
        structured = json.dumps(report, indent=2) + "\n"
        if args.artifact_dir:
            args.artifact_dir.mkdir(parents=True, exist_ok=True)
            (args.artifact_dir / "summary.md").write_text(formatted, encoding="utf-8")
            (args.artifact_dir / "diagnostics.json").write_text(structured, encoding="utf-8")
        sys.stdout.write(structured if args.json else formatted)
        return 0
    except (EvidenceUnavailable, OSError, ValueError, TypeError, KeyError):
        print("Diagnostic collection incomplete: GitHub data unavailable or malformed. "
              "Check gh authentication and GitHub Actions; no result was inferred.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
