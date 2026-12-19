"""Render both trusted workflow_run reports from one in-memory metadata read."""

import argparse
import json
from pathlib import Path
import sys
import subprocess

from . import ci_evidence as evidence
from . import ci_known_incidents as incidents
from . import pr_ci_diagnostics as diagnostics


# Exact archived source annotations only. These labels are not an independent
# runtime/profile measurement or a classification of any newly observed run.
ADVISORIES = {
    ("failed-policy-preflight", "provider-neutral", "failure"):
        "recorded provider-neutral policy failure; review the known fix before rerunning",
    ("configuration-rehearsal", "azure", "success"):
        "recorded Azure config-only success; native release proof is still required",
    ("no-work-on-assigned-runner", "azure", "success"):
        "recorded AWS-only job skipped on Azure; no AWS coverage was added",
}
UNKNOWN = "Known CI incident advisory: unknown; no exact trusted historical match established."


def advisory(result, ref, repo):
    if (result.get("jobsState") != "observed" or
            result.get("sourceState") not in {"success", "failure"}):
        return UNKNOWN
    try:
        if incidents.git(repo, "rev-parse", "HEAD").stdout.strip() != ref.encode("ascii"):
            return UNKNOWN
        rows = incidents.catalog(repo, ref)
        observed = {key: result[other] for key, other in
                    (("run", "runId"), ("attempt", "runAttempt"), ("head", "headSha"))}
        matches = []
        for row in rows:
            src = row["source"]
            if any(src[key] != value for key, value in observed.items()):
                continue
            jobs = [job for job in result["jobs"] if job["jobId"] == src["job"]]
            if len(jobs) != 1:
                continue
            match = ADVISORIES.get((src["evidenceClass"], src["profile"], jobs[0]["state"]))
            if match:
                matches.append(match)
        if len(matches) == 1:
            return f"Known CI incident advisory ({ref[:12]}): {matches[0]}."
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError,
            subprocess.SubprocessError):
        pass
    return UNKNOWN


def observe(repo, event, output, diagnostics_dir, trusted_catalog_ref=None):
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
    if trusted_catalog_ref is not None:
        print(advisory(classified, trusted_catalog_ref, Path(__file__).resolve().parents[2]))
    if aggregate_error:
        raise ValueError("one or more metadata reports unavailable")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--event", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--artifact-dir", type=Path, required=True)
    parser.add_argument("--trusted-catalog-ref", help="Exact trusted observer checkout, never PR head")
    args = parser.parse_args()
    try:
        if not evidence.SAFE_REPO.fullmatch(args.repo):
            raise ValueError("invalid repo")
        observe(args.repo, json.loads(args.event.read_text(encoding="utf-8")), args.output, args.artifact_dir,
                trusted_catalog_ref=args.trusted_catalog_ref)
    except (diagnostics.EvidenceUnavailable, OSError, ValueError, TypeError, KeyError):
        missing_output = not args.output.exists()
        if missing_output:
            evidence.write(args.output, {"status": "unavailable", "reason": "invalid-or-unavailable-github-metadata"})
        if args.trusted_catalog_ref is not None and missing_output:
            print(UNKNOWN)
        print("CI observation incomplete; see available evidence. No successful result inferred.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
