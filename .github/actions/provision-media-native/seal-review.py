"""Fetch immutable review inputs and seal only a verified GitHub decision."""
from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
from media_review_authority import REPO, REVIEW_WORKFLOW, ReviewRejected, authorize, strict_object

FILES = dict(request=".github/media-reference-review/intent.json",
             bundle=".github/media-reference-review/bundle.json")
NO_TOKEN = {"GH_TOKEN": "", "GITHUB_TOKEN": ""}
HEX = re.compile(r"[a-f0-9]{40}")


def api(path, max_size=2 * 1024 * 1024):
    try:
        result = subprocess.run(["gh", "api", f"repos/{REPO}/{path}"], check=True,
                                capture_output=True, timeout=20)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ReviewRejected("github-review-api-unavailable") from exc
    if len(result.stdout) > max_size:
        raise ReviewRejected("github-review-response-too-large")
    return json.loads(result.stdout, object_pairs_hook=strict_object)


def contents(key, commit):
    info = api(f"contents/{FILES[key]}?ref={commit}")
    if (info.get("type") != "file" or info.get("path") != FILES[key]
            or info.get("encoding") != "base64" or not HEX.fullmatch(info.get("sha", ""))):
        raise ReviewRejected("unexpected-github-review-content")
    payload = base64.b64decode("".join(info["content"].split()), validate=True)
    return payload, info["sha"]


def parse_int(name):
    v = os.environ[name]
    if not re.fullmatch(r"[1-9][0-9]{0,18}", v):
        raise ReviewRejected("invalid-" + name.lower())
    return int(v)


def main():
    run_id = parse_int("BASE2_REVIEW_RUN")
    workflow_id = parse_int("BASE2_REVIEW_WORKFLOW_ID")
    review_head = os.environ["BASE2_REVIEW_HEAD"]
    candidate = os.environ["BASE2_REVIEWED_CANDIDATE"]
    tree = os.environ["BASE2_REVIEWED_TREE"]
    if not all(HEX.fullmatch(v) for v in (review_head,candidate,tree)):
        raise ReviewRejected("invalid-exact-source")
    request, request_blob = contents("request", review_head)
    bundle, _ = contents("bundle", review_head)
    if hashlib.sha256(bundle).hexdigest() != os.environ["BASE2_EXPECTED_BUNDLE"]:
        raise ReviewRejected("selected-runner-bundle-digest-mismatch")
    run = api(f"actions/runs/{run_id}")
    decisions = api(f"actions/runs/{run_id}/approvals")
    source = api(f"git/commits/{candidate}")
    metadata = api(f"actions/workflows/{workflow_id}")
    if metadata.get("id") != workflow_id or metadata.get("path") != REVIEW_WORKFLOW:
        raise ReviewRejected("unexpected-registered-review-workflow")
    expected = dict(candidateCommit=candidate,candidateTree=tree,evidenceRunId=parse_int("BASE2_MEDIA_EVIDENCE_RUN"),
                    evidenceAttempt=parse_int("BASE2_MEDIA_EVIDENCE_ATTEMPT"))
    approval = authorize(bundle=bundle,expected_candidate=expected,request_bytes=request,request_git_blob=request_blob,
                         run=run,decisions=decisions,source_commit=source,expected_run_id=run_id,
                         expected_review_head=review_head,expected_workflow_id=workflow_id)
    evidence_job = parse_int("BASE2_EVIDENCE_JOB")
    evidence_head = os.environ["BASE2_EVIDENCE_HEAD"]
    if not HEX.fullmatch(evidence_head):
        raise ReviewRejected("invalid-evidence-head")
    path = Path(__file__).with_name("verify-worker-evidence.py")
    spec = importlib.util.spec_from_file_location("worker_evidence",path)
    verification = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(verification)
    capture = api(f"actions/runs/{expected['evidenceRunId']}")
    job = api(f"actions/jobs/{evidence_job}")
    logs = subprocess.run(["gh","api",f"repos/{REPO}/actions/jobs/{evidence_job}/logs"],
                          check=True, capture_output=True, timeout=25).stdout
    if not verification.prove(run=capture,job=job,logs=logs,repo=REPO,
                               evidence_run=expected["evidenceRunId"],evidence_attempt=expected["evidenceAttempt"],
                               evidence_head=evidence_head,evidence_job=evidence_job,candidate=candidate,
                               image=os.environ["BASE2_OBSERVED_RUNNER_IMAGE"],
                               kernel=os.environ["BASE2_OBSERVED_RUNNER_KERNEL"]):
        raise ReviewRejected("selected-runner-is-not-the-reviewed-capture-worker")
    data = (json.dumps(dict(authorization=approval,bundleText=bundle.decode("utf-8")),
                       ensure_ascii=True,sort_keys=True) + "\n").encode()
    if len(data) > 1024 * 1024:
        raise ReviewRejected("sealed-receipt-too-large")
    # The pinned composite runs before any candidate checkout. Hand the trusted
    # bytes over stdin so sudo never opens a user-controlled filesystem input.
    shell = ('set -e; directory=/var/lib/base2-media-approval; umask 022; '
             'mkdir -m 0755 -- "$directory"; '
             'target="$directory/receipt.json"; set -C; '
             'cat > "$target"; chmod 0444 "$target"')
    subprocess.run(["/usr/bin/sudo","-n","/bin/bash","-c",shell],input=data,check=True,
                   env={**os.environ,**NO_TOKEN},timeout=8)
    print("Media reference authorization verified: exact GitHub decision and source-bound bundle.")


if __name__ == "__main__":
    try:
        main()
    except (ReviewRejected, ValueError, KeyError, OSError, subprocess.SubprocessError) as exc:
        reason = str(exc) if isinstance(exc, ReviewRejected) else type(exc).__name__
        print(f"::error::Media review authorization failed: {reason}", file=sys.stderr)
        raise SystemExit(2) from None
