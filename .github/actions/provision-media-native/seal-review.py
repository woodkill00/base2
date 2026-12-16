"""Fetch immutable review inputs and seal only a verified GitHub decision."""
from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
import os
import re
import runpy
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


def read_profile(worker, registration):
    run_id = registration["approvalRunId"]
    workflow_id = registration["approvalWorkflowId"]
    review_head = registration["approvalHeadSha"]
    candidate = registration["candidateCommit"]
    tree = registration["candidateTree"]
    request, request_blob = contents("request", review_head)
    bundle, _ = contents("bundle", review_head)
    if hashlib.sha256(bundle).hexdigest() != registration["bundleSha256"]:
        raise ReviewRejected("runner-bundle-digest-mismatch")
    run = api(f"actions/runs/{run_id}")
    decisions = api(f"actions/runs/{run_id}/approvals")
    source = api(f"git/commits/{candidate}")
    metadata = api(f"actions/workflows/{workflow_id}")
    if metadata.get("id") != workflow_id or metadata.get("path") != REVIEW_WORKFLOW:
        raise ReviewRejected("unexpected-registered-review-workflow")
    expected = dict(candidateCommit=candidate, candidateTree=tree,
                    evidenceRunId=registration["evidenceRunId"],
                    evidenceAttempt=registration["evidenceAttempt"])
    approval = authorize(bundle=bundle,expected_candidate=expected,request_bytes=request,request_git_blob=request_blob,
                         run=run,decisions=decisions,source_commit=source,expected_run_id=run_id,
                         expected_review_head=review_head,expected_workflow_id=workflow_id)
    evidence_job = registration["evidenceJobId"]
    evidence_head = registration["evidenceHeadSha"]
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
                               image=worker["image"],kernel=worker["kernel"]):
        raise ReviewRejected("profile-runner-does-not-match-reviewed-capture-worker")
    return dict(authorization=approval,bundleText=bundle.decode("utf-8"))


def build_receipt(catalog, actual, selector, verify=read_profile):
    try:
        selected, _ = selector["inspect"](catalog, actual)
    except ValueError as exc:
        raise ReviewRejected(str(exc)) from exc
    if selected is None:
        raise ReviewRejected("runner-fingerprint-not-reviewed")
    profiles = catalog["profiles"]
    if not 1 <= len(profiles) <= 4:
        raise ReviewRejected("runner-catalog-outside-seal-limit")
    source_keys = {(x["authorization"]["candidateCommit"], x["authorization"]["candidateTree"]) for x in profiles}
    if len(source_keys) != 1:
        raise ReviewRejected("runner-catalog-source-mismatch")
    for key in ("approvalRunId", "approvalHeadSha", "evidenceRunId", "evidenceJobId", "bundleSha256"):
        if len({x["authorization"][key] for x in profiles}) != len(profiles):
            raise ReviewRejected("runner-catalog-reuses-" + key)
    items = []
    active = None
    for entry in sorted(profiles,key=lambda x: selector["fingerprint"](x["worker"])):
        worker = entry["worker"]
        identity = "runner-" + hashlib.sha256(json.dumps(worker,sort_keys=True,separators=(",",":")).encode()).hexdigest()[:24]
        try:
            seal = verify(worker, entry["authorization"])
        except ReviewRejected as exc:
            raise ReviewRejected(f"{identity}: {exc}") from exc
        if worker == actual:
            if active is not None:
                raise ReviewRejected("ambiguous-active-runner")
            active = identity
        items.append(dict(profile=identity,seal=seal))
    if active is None:
        raise ReviewRejected("missing-active-runner")
    if len(items) == 1:
        return items[0]["seal"]
    return dict(schemaVersion=2,activeProfile=active,reviews=items)


def main():
    selector = runpy.run_path(str(Path(__file__).with_name("select-runner.py")))
    try:
        catalog = selector["read_catalog"](Path(os.environ["GITHUB_WORKSPACE"]))
        observed = selector["observe"]()
    except ValueError as exc:
        raise ReviewRejected(str(exc)) from exc
    receipt = build_receipt(catalog, observed, selector)
    data = (json.dumps(receipt, ensure_ascii=True,sort_keys=True) + "\n").encode()
    if len(data) > 4 * 1024 * 1024:
        raise ReviewRejected("sealed-receipt-too-large")
    # The pinned composite runs before any candidate checkout. Hand the trusted
    # bytes over stdin so sudo never opens a user-controlled filesystem input.
    shell = ('set -e; directory=/var/lib/base2-media-approval; umask 022; '
             'mkdir -m 0755 -- "$directory"; '
             'target="$directory/receipt.json"; set -C; '
             'cat > "$target"; chmod 0444 "$target"')
    subprocess.run(["/usr/bin/sudo","-n","/bin/bash","-c",shell],input=data,check=True,
                   env={**os.environ,**NO_TOKEN},timeout=8)
    print("Media reference authorization verified: exact GitHub decisions and source-bound bundles.")


if __name__ == "__main__":
    try:
        main()
    except (ReviewRejected, ValueError, KeyError, OSError, subprocess.SubprocessError) as exc:
        reason = str(exc) if isinstance(exc, ReviewRejected) else type(exc).__name__
        print(f"::error::Media review authorization failed: {reason}", file=sys.stderr)
        raise SystemExit(2) from None
