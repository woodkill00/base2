"""Read the exact capture job's runner proof without ever exposing raw logs."""
from __future__ import annotations
import json
import re

CAPTURE_WORKFLOW = ".github/workflows/pr107-native-candidate-capture-once.yml"
ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
WORKER = re.compile(r"runnerImage=([A-Za-z0-9._+-]+) kernel=([A-Za-z0-9._+-]+)")


def prove(*, run, job, logs, repo, evidence_run, evidence_attempt, evidence_head,
          evidence_job, candidate, image, kernel):
    if not (run.get("id")==evidence_run and run.get("head_sha")==evidence_head
            and run.get("run_attempt")==evidence_attempt and run.get("path")==CAPTURE_WORKFLOW
            and run.get("event")=="push" and run.get("status")=="completed"
            and run.get("head_branch")=="base2-media-reference-approval"
            and all((run.get(k) or {}).get("full_name")==repo for k in ("repository","head_repository"))
            and job.get("id")==evidence_job and job.get("run_id")==evidence_run
            and job.get("name")=="browser" and job.get("status")=="completed"):
        return False
    if not 0<len(logs)<=1024*1024:
        return False
    workers=[]; proved=[]; sources=[]
    for raw in logs.decode("utf-8", "replace").splitlines():
        # Match the actual emitted line, not the workflow echo of its shell code.
        payload=ANSI.sub("",raw).partition(" ")[2].strip()
        match=WORKER.fullmatch(payload)
        if match:
            workers.append(match.groups())
        if not payload.startswith("{"):
            continue
        try:
            val=json.loads(payload)
        except ValueError:
            continue
        if not isinstance(val,dict):
            continue
        if val.get("stage")=="protected-source":
            sources.append(val.get("base"))
        if val.get("key")=="actual-test-renderer-proof":
            p=val.get("value")
            if isinstance(p,dict) and isinstance(p.get("renderer"),dict):
                proved.append(p.get("exactBrowserProcess") is True and p["renderer"].get("seccomp")==2)
    return workers==[(image,kernel)] and sources==[candidate] and proved==[True]
