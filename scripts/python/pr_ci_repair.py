"""One opt-in, deterministic repair round for a Base2 draft PR."""

import argparse
import hashlib
import json
import re
import subprocess
import sys
import time
from pathlib import Path

from pr_ci_diagnostics import (
    EvidenceUnavailable, PILOT_BRANCH, PILOT_NAME, WORKFLOWS, api, pr_report, required_workflows, status,
)

REPO = "woodkill00/base2"
E2E_PATH = ".github/workflows/ci-e2e.yml"
E2E = WORKFLOWS[E2E_PATH]
LOCK_PATH = "e2e/package-lock.json"
PACKAGE_PATH = "e2e/package.json"
PACKAGE_DIGEST = "8056c938193c6ad0b0f274837cda4cd768fc4cee26e2e349bfefb83abfa498d3"
WORKFLOW_DIGEST = "82e5f59ef078a8b8e0a0ba5ac6b6159eddfd92d443b67aefea93ae75b3db7ccc"
LOCK_DIGEST = "54c19d6777af94ca439c21fd3f3976ff405d4321f8ce3dd8dc3d45b36fff2353"
RUNNER_LINE = b"    runs-on: ubuntu-latest\n"
RECIPE = "e2e-playwright-ubuntu24"
SIGNATURE = re.compile(
    r"(?m)^(?:.*?\s)?(?:Error: )?ERROR: Playwright does not support chromium on ubuntu26\.04-x64\s*$"
)
EXPECTED_STEPS = {
    PILOT_NAME: {"wizard-pilot": {"Verify two isolated Docker previews"}},
    "CI (contract)": {"contract": {"Check contract vs runtime"}},
    "CI (perf-smoke)": {"perf": {"Test live-target policy"}},
    "CI (smoke)": {"smoke": {"Smoke checks"}},
    "Option1 Guard": {"guard": {"OK"}},
    "Sync Environment Configuration": {"sync-config": {"Configuration is synchronized"}},
    "security": {
        "gitleaks": {"Run gitleaks"}, "semgrep": {"Run Semgrep SAST"},
        "pip-audit": {"Audit Python dependencies"}, "npm-audit": {"Audit frontend deps"},
        "node-licenses": {"Check Node licenses"}, "python-licenses": {"Validate licenses (allowlist)"},
        "supply-chain-policy": {"Validate license, package, provenance, and generated-artifact policy"},
        "sbom-scan": {"Scan with Grype", "Scan media inspector image"},
    },
    "CI (frontend)": {"frontend": {
        "Test", "Shared layout contracts and visual evidence", "Approved Volcano design preservation",
        "Volcano user journey states", "Enabled optional module journeys",
    }},
    E2E: {"e2e": {"Run Playwright"}},
    "CI (repo guards)": {"repo-guards": {"PR diagnostics contract and replay tests", "PR repair loop regression tests"}},
    "CI (backend)": {"api": {"Pytest (unit only, with coverage)"}, "django": {"Pytest (unit only, with coverage)"},
                     "backend-integration": {"API integration (core)", "API integration (optional modules)",
                                             "API integration (email outbox)", "API integration (restricted preview media)"}},
}


class StopRepair(Exception):
    """A trusted precondition did not hold."""


def checked(*argv, cwd=None, timeout=60, env=None):
    try:
        return subprocess.run(argv, cwd=cwd, env=env, check=True, text=True,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              timeout=timeout).stdout
    except (OSError, subprocess.SubprocessError):
        raise StopRepair(f"{argv[0]} operation failed; check local auth/setup and draft head.") from None


def draft(number):
    p = api(REPO, f"pulls/{number}")
    h, b = p["head"], p["base"]
    if (p["number"] != number or p["state"] != "open" or p["draft"] is not True
            or (h["repo"] or {}).get("full_name") != REPO
            or (b["repo"] or {}).get("full_name") != REPO or b["ref"] != "main"
            or not re.fullmatch(r"[0-9]{3}-[a-z0-9][a-z0-9-]{0,95}", h["ref"])
            or not re.fullmatch(r"[a-f0-9]{40}", h["sha"])):
        raise StopRepair("Expected an open same-repository Base2 feature draft targeting main.")
    return h["ref"], h["sha"]


def jobs_for(workflow):
    if workflow.get("evidence_incomplete") or workflow["state"] not in {"failure", "success"}:
        raise StopRepair("Workflow evidence is unavailable or not terminal.")
    return api(REPO, f"actions/runs/{workflow['id']}/attempts/{workflow['latest_attempt']}/jobs?per_page=100",
               "jobs")


def recipe(source, lock, package, logs):
    # Match exact, reviewed inputs; a log line alone never grants write authority.
    if (hashlib.sha256(source).hexdigest() != WORKFLOW_DIGEST
            or hashlib.sha256(lock).hexdigest() != LOCK_DIGEST
            or hashlib.sha256(package).hexdigest() != PACKAGE_DIGEST
            or source.count(RUNNER_LINE) != 1
            or not SIGNATURE.search(logs)):
        return None
    return source.replace(RUNNER_LINE, b"    runs-on: ubuntu-24.04\n", 1)


def collect_failed_jobs(report, budget=12):
    evidence, candidate = [], None
    for name, workflow in report["workflows"].items():
        if workflow["state"] != "failure" or workflow.get("evidence_incomplete"):
            continue
        failed = [j for j in jobs_for(workflow) if status(j) == "failure"]
        for job in failed:
            job_id, run_id = int(job["id"]), int(workflow["id"])
            if min(job_id, run_id) < 1:
                raise StopRepair("Invalid failing job identity.")
            steps = [s for s in job["steps"] if status(s) == "failure"]
            entry = {"workflow": name, "job": job_id,
                     "url": f"https://github.com/{REPO}/actions/runs/{run_id}/job/{job_id}",
                     "failed_steps": [int(s["number"]) for s in steps], "log_evidence": "budget_exhausted"}
            evidence.append(entry)
            if budget <= 0:
                continue
            budget -= 1
            try:
                logs = checked("gh", "run", "view", "--repo", REPO, "--job", str(job_id), "--log-failed")
            except StopRepair:
                entry["log_evidence"] = "unavailable"
                continue
            entry["log_evidence"] = "read" if logs.strip() else "empty"
            if (report["state"] == "non_green" and name == E2E and len(failed) == 1 and job["name"] == "e2e"
                    and steps and steps[0]["name"] == "Install Playwright browser" and SIGNATURE.search(logs)):
                candidate = (job_id, logs)
                entry["signature"] = RECIPE
    return evidence, candidate


def verify_once(report, sha):
    if report["pr_head_sha"] != sha or report["stale_head"]:
        return "head_changed"
    if any(w["state"] in {"not_observed", "queued", "in_progress", "pending", "waiting",
                         "requested"} for w in report["workflows"].values()):
        return "pending"
    if report["state"] != "all_observed_workflows_succeeded":
        return "not_green"
    for name, required in EXPECTED_STEPS.items():
        if name == PILOT_NAME and not report.get("pilot_required"):
            continue
        if name not in report["workflows"]:
            return "required_job_not_verified"
        jobs = jobs_for(report["workflows"][name])
        for job_name, wanted in required.items():
            matched = [j for j in jobs if j["name"] == job_name and status(j) == "success"]
            if len(matched) != 1:
                return "required_job_not_verified"
            got = {s["name"] for s in matched[0]["steps"] if status(s) == "success"}
            if not wanted <= got:
                return "required_step_not_verified"
    return "passed"


def run_git(root, *args):
    return checked("git", "-c", "core.hooksPath=/dev/null", *args, cwd=root)


def clean_exact(root, branch, sha):
    remote = f"https://github.com/{REPO}.git\n"
    if (run_git(root, "remote", "get-url", "--push", "--all", "origin") != remote
            or run_git(root, "status", "--porcelain", "--untracked-files=all")
            or run_git(root, "rev-parse", "HEAD").strip() != sha
            or run_git(root, "ls-remote", "origin", f"refs/heads/{branch}") != f"{sha}\trefs/heads/{branch}\n"):
        raise StopRepair("Use a clean exact-head checkout and the canonical GitHub remote.")


def terminal_inventory(sha, branch):
    records = api(REPO, f"actions/runs?event=pull_request&head_sha={sha}&per_page=100",
                  "workflow_runs")
    newest = {}
    scope = required_workflows(branch == PILOT_BRANCH)
    for run in records:
        path = run["path"].split("@", 1)[0]
        if (path in scope and run["head_sha"] == sha and run["head_branch"] == branch
                and (run.get("head_repository") or {}).get("full_name") == REPO
                and (path not in newest or run["id"] > newest[path]["id"])):
            newest[path] = run
    return len(newest) == len(scope) and all(r["status"] == "completed" for r in newest.values())


def wait_for_new_head(number, new_sha, budget):
    until = time.monotonic() + budget
    while True:
        branch, observed = draft(number)
        if observed != new_sha:
            return "head_changed"
        result = verify_once(pr_report(REPO, number), new_sha) if terminal_inventory(new_sha, branch) else "pending"
        if result != "pending" or time.monotonic() >= until:
            return result
        time.sleep(min(30, max(0, until - time.monotonic())))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pr", type=int, required=True)
    parser.add_argument("--apply", action="store_true", help="Commit and push one known fix.")
    parser.add_argument("--verify", metavar="HEAD", help="Check a published repair head without writing.")
    parser.add_argument("--wait-seconds", type=int, default=900)
    args = parser.parse_args()
    if (args.pr < 1 or not 0 <= args.wait_seconds <= 1800 or (args.apply and args.verify)
            or (args.verify and not re.fullmatch(r"[a-f0-9]{40}", args.verify))):
        parser.error("positive PR, wait 0–1800 seconds, and either --apply or --verify HEAD")
    try:
        branch, old = draft(args.pr)
        if args.verify:
            result = wait_for_new_head(args.pr, args.verify, args.wait_seconds)
            print(json.dumps({"state": result, "head": args.verify}))
            return 0 if result == "passed" else 2
        report = pr_report(REPO, args.pr)
        if report["pr_head_sha"] != old or report["stale_head"]:
            raise StopRepair("Draft head changed during collection.")
        evidence, source = collect_failed_jobs(report)
        root = Path(__file__).resolve().parents[2]
        workflow, lockfile = root / E2E_PATH, root / LOCK_PATH
        package = root / PACKAGE_PATH
        replacement = recipe(workflow.read_bytes(), lockfile.read_bytes(),
                             package.read_bytes(), source[1]) if source else None
        plan = {"pr": args.pr, "head": old, "recipe": RECIPE if replacement else None,
                "source_job": source[0] if source else None, "failed_jobs": evidence,
                "checks": f"https://github.com/{REPO}/pull/{args.pr}/checks",
                "other_failures": sorted(n for n, w in report["workflows"].items()
                                         if n != E2E and w["state"] != "success")}
        if not replacement or not args.apply:
            plan["state"] = "repair_available" if replacement else "needs_review"
            print(json.dumps(plan))
            return 0 if replacement else 2
        clean_exact(root, branch, old)
        if (draft(args.pr) != (branch, old) or any(p.resolve() != p for p in (workflow, lockfile, package))
                or recipe(workflow.read_bytes(), lockfile.read_bytes(),
                          package.read_bytes(), source[1]) != replacement):
            raise StopRepair("Draft or file identity changed before repair.")
        workflow.write_bytes(replacement)
        run_git(root, "diff", "--no-ext-diff", "--check")
        if run_git(root, "diff", "--no-ext-diff", "--name-only") != E2E_PATH + "\n":
            raise StopRepair("Unexpected modifications; no commit was created.")
        run_git(root, "add", "--", E2E_PATH)
        run_git(root, "commit", "-m", "Pin Base2 E2E runner to Ubuntu 24.04", "--", E2E_PATH)
        new = run_git(root, "rev-parse", "HEAD").strip()
        if draft(args.pr) != (branch, old):
            raise StopRepair("Draft head changed; the local commit was not pushed.")
        run_git(root, "push", "origin", f"{new}:refs/heads/{branch}")
        plan.update(pushed_head=new, state="published")
        print(json.dumps(plan), flush=True)
        result = wait_for_new_head(args.pr, new, args.wait_seconds)
        print(json.dumps({"state": result, "head": new}))
        return 0 if result == "passed" else 2
    except (EvidenceUnavailable, StopRepair, OSError, KeyError, TypeError, ValueError) as exc:
        print(str(exc) if isinstance(exc, StopRepair) else "Repair evidence unavailable or invalid.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
