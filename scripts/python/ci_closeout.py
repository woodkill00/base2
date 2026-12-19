"""Offline, advisory closeout ledger from the existing sanitized CI evidence index."""

import argparse
import json
import os
from pathlib import Path
import stat
import sys

from .ci_evidence import EVENTS, SHA, registry, uint
from .pr_ci_diagnostics import RESULTS


FAILED = {"failure", "timed_out", "startup_failure", "action_required"}
STOPPED = {"skipped", "cancelled", "stale", "neutral"}
EVIDENCE = {"missing", "unavailable", "expired", "origin-unverified", "producer-not-executed"}
ARTIFACT = {"expired", "retained", "origin-unverified"}
CLEANUP_STEPS = {"CI (smoke)": {"Stop stack"}}
MAX_BYTES = 2 * 1024 * 1024


def require(condition):
    if not condition:
        raise ValueError("invalid or mismatched evidence")


def unique(pairs):
    d = dict(pairs)
    require(len(d) == len(pairs))
    return d


def read_index(path):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        m = os.fstat(f.fileno())
        require(stat.S_ISREG(m.st_mode) and 0 < m.st_size <= MAX_BYTES)
        raw = f.read(MAX_BYTES + 1)
    require(len(raw) <= MAX_BYTES)
    return json.loads(raw, object_pairs_hook=unique)


def bounded_state(value, allowed):
    return value if isinstance(value, str) and value in allowed else "unknown"


def list_bound(value, limit):
    require(type(value) is list and len(value) <= limit)
    return value


def project(index, head, run, attempt, expected_jobs=None):
    require(SHA.fullmatch(head) and type(expected_jobs) in (list, type(None)))
    require((index["headSha"], uint(index["runId"]), uint(index["runAttempt"])) == (head, run, attempt))
    expect = None if expected_jobs is None else [uint(j) for j in list_bound(expected_jobs, 100)]
    require(expect is None or len(set(expect)) == len(expect) > 0)

    # Registry names and step labels, not arbitrary log or job strings.
    names = [r for r in registry().values() if r["name"] == index["workflow"]]
    require(len(names) == 1)
    rules = names[0]
    allowed = set(rules.get("steps", []))
    retained = set(rules.get("uploads", {})) | set(rules.get("uploadPatterns", {}))
    retained.add("Retain job evidence receipt")
    cleanup = CLEANUP_STEPS.get(rules["name"], set())
    job_state = bounded_state(index["jobsState"], {"observed", "unavailable", "no-jobs-observed"})
    artifact_state = bounded_state(index["artifactState"], {"observed", "unavailable"})
    source_state = bounded_state(index["sourceState"], RESULTS | {"unknown","historical-attempt"})
    require(job_state != "unknown" and artifact_state != "unknown")
    jobs = {}
    warnings = []
    for job in list_bound(index["jobs"], 100):
        jid = uint(job["jobId"])
        require(jid not in jobs)
        steps = {}
        for step in list_bound(job["steps"], 250):
            n = uint(step["step"])
            require(n not in steps)
            label = step.get("name")
            label = label if isinstance(label, str) and label in allowed else None
            role = "cleanup" if label in cleanup else "retention" if label in retained else "check-or-setup"
            state = bounded_state(step.get("state"), RESULTS | {"unknown"})
            row = {"step":n,"state":state,"role":role}
            if label:
                row["stage"] = label
            ev = bounded_state(step.get("evidence"), EVIDENCE)
            if "evidence" in step:
                row["retentionEvidence"] = ev
            steps[n] = row
        ordered = [steps[n] for n in sorted(steps)]
        earliest = next((s for s in ordered if s["state"] in FAILED), None)
        failures = []
        for step in ordered:
            if step["state"] in FAILED:
                after = earliest is not None and earliest["step"] < step["step"]
                classification = ("later-retention-or-cleanup-failure" if after and
                                  step["role"] in {"cleanup", "retention"} else "observed-failure")
                failures.append(dict(step, relation=classification))
            if ("retentionEvidence" in step and step["retentionEvidence"] != "producer-not-executed"
                    and step["retentionEvidence"] in EVIDENCE):
                warnings.append({"jobId":jid,"step":step["step"],"role":"evidence",
                                 "status":step["retentionEvidence"]})
        state = bounded_state(job.get("state"), RESULTS | {"unknown"})
        jobs[jid] = dict(jobId=jid,state=state,firstFailedStage=earliest,
                         causalDiagnosis="requires-source-evidence" if earliest or state in FAILED else "not-established",
                         failedStages=failures,
                         notCompleted=[s for s in ordered if s["state"] in STOPPED or s["state"] != "success" and s["state"] not in FAILED],
                         cleanupStages=[s for s in ordered if s["role"] == "cleanup"],
                         cleanupVerification="not-established")
        if state in FAILED and not earliest:
            warnings.append({"jobId":jid,"role":"first-stage","status":"not-observed"})
    require(job_state == "observed" or not jobs)

    artifacts = {}
    for artifact in list_bound(index["artifacts"], 512):
        ident = uint(artifact["id"])
        require(ident not in artifacts)
        state = bounded_state(artifact.get("state"), ARTIFACT)
        raw_attempt = artifact.get("declaredAttempt")
        declared = uint(raw_attempt) if raw_attempt is not None else None
        if declared != attempt and state == "retained":
            state = "origin-unverified"
        artifacts[ident] = {"artifactId":ident,"state":state,"attemptNamed":declared==attempt,
                            "contentsVerified":False}
    require(artifact_state == "observed" or not artifacts)
    missing = None if expect is None or job_state == "unavailable" else sorted(set(expect)-set(jobs))
    inventory = ("unavailable" if job_state == "unavailable" else "unknown-expectations" if expect is None else
                 "observed-missing" if missing else "observed-agrees" if set(expect)==set(jobs) else "observed-surplus")
    failed_jobs = sorted(j for j,v in jobs.items() if v["state"] in FAILED or v["firstFailedStage"] is not None)
    if failed_jobs:
        next_action = "inspect-first-observed-stage-per-job-before-proposing-repair"
    elif inventory != "observed-agrees" or warnings:
        next_action = "verify-job-inventory-and-retained-proof"
    else:
        next_action = "verify-required-verdict-separately"
    return dict(schemaVersion=1,kind="advisory-ci-closeout",headSha=head,runId=run,runAttempt=attempt,
                workflow=rules["name"],event=bounded_state(index.get("event"),EVENTS),sourceState=source_state,
                independentFailureJobs=failed_jobs,jobInventory=inventory,missingJobIds=missing,
                jobs=[jobs[j] for j in sorted(jobs)],artifactInventory=artifact_state,
                artifacts=[artifacts[a] for a in sorted(artifacts)],warnings=warnings,nextAction=next_action,
                requiredVerdictVerified=False,repairExecuted=False)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("index", type=Path)
    p.add_argument("--head", required=True)
    p.add_argument("--run", type=uint, required=True)
    p.add_argument("--attempt", type=uint, required=True)
    p.add_argument("--expected-job", action="append", type=uint,
                   help="Explicit trusted same-attempt job ID; omit if expectation is unknown")
    a = p.parse_args(argv)
    try:
        print(json.dumps(project(read_index(a.index),a.head,a.run,a.attempt,a.expected_job),sort_keys=True))
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        print('{"status":"incomplete","cause":"identity-or-sanitized-index-invalid","requiredVerdictVerified":false}')
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
