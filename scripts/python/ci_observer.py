"""Render both trusted workflow_run reports from one in-memory metadata read."""

import argparse
import json
from pathlib import Path
import sys

from . import ci_evidence as evidence
from . import pr_ci_diagnostics as diagnostics


def observe(repo, event, output, diagnostics_dir):
    run = event["workflow_run"]
    rid, attempt = evidence.uint(run["id"]), evidence.uint(run["run_attempt"])
    path = run["path"].split("@", 1)[0]
    sha = run["head_sha"]
    if (event["repository"]["full_name"] != repo or not evidence.SHA.fullmatch(sha)
            or run["status"] != "completed" or path not in evidence.registry()):
        raise ValueError("wrong workflow_run identity")
    run_path = f"actions/runs/{rid}"
    allowed = {(run_path, None),
               (f"{run_path}/attempts/{attempt}/jobs?per_page=100", "jobs"),
               (f"{run_path}/artifacts?per_page=100", "artifacts")}
    memo = {}
    identity_conflict = False

    def fetch(reponame, endpoint, key=None):
        nonlocal identity_conflict
        slot = endpoint, key
        if reponame != repo or slot not in allowed:
            raise ValueError("out-of-scope metadata request")
        if slot not in memo:
            try:
                memo[slot] = diagnostics.api(repo, endpoint, key)
            except diagnostics.EvidenceUnavailable:
                memo[slot] = diagnostics.EvidenceUnavailable
        result = memo[slot]
        if result is diagnostics.EvidenceUnavailable:
            raise diagnostics.EvidenceUnavailable
        if endpoint == run_path:
            try:
                same = (evidence.uint(result["id"]) == rid and result["head_sha"] == sha
                        and result["event"] == run["event"] and result["path"].split("@", 1)[0] == path
                        and evidence.uint(result["run_attempt"]) >= attempt)
            except (ValueError, TypeError, KeyError, AttributeError):
                same = False
            if not same:
                identity_conflict = True
                raise ValueError("run identity mismatch")
        return result

    aggregate_error = False
    try:
        classified = evidence.retrieve(repo, rid, attempt, fetch=fetch)
    except (diagnostics.EvidenceUnavailable, OSError, ValueError, TypeError, KeyError):
        classified = {"status": "unavailable", "reason": "invalid-or-unavailable-github-metadata"}
        aggregate_error = True
    evidence.write(output, classified)
    evidence.print_result(classified)

    if run["event"] == "pull_request" and run.get("conclusion") != "success":
        try:
            if identity_conflict or path not in diagnostics.PR_WORKFLOWS:
                raise ValueError("wrong workflow_run identity")
            report = {"repository": repo, "workflows": {
                diagnostics.PR_WORKFLOWS[path]: diagnostics.run_report(repo, run, fetch=fetch)}}
            formatted = diagnostics.render(report)
            diagnostics_dir.mkdir(parents=True, exist_ok=True)
            (diagnostics_dir / "summary.md").write_text(formatted, encoding="utf-8")
            (diagnostics_dir / "diagnostics.json").write_text(json.dumps(report, indent=2)+"\n", encoding="utf-8")
            print(formatted)
        except (diagnostics.EvidenceUnavailable, OSError, ValueError, TypeError, KeyError):
            aggregate_error = True
    if aggregate_error:
        raise ValueError("one or more metadata reports unavailable")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--event", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--artifact-dir", type=Path, required=True)
    args = parser.parse_args()
    try:
        if not evidence.SAFE_REPO.fullmatch(args.repo):
            raise ValueError("invalid repo")
        observe(args.repo, json.loads(args.event.read_text(encoding="utf-8")), args.output, args.artifact_dir)
    except (diagnostics.EvidenceUnavailable, OSError, ValueError, TypeError, KeyError):
        if not args.output.exists():
            evidence.write(args.output, {"status": "unavailable", "reason": "invalid-or-unavailable-github-metadata"})
        print("CI observation incomplete; see available evidence. No successful result inferred.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
