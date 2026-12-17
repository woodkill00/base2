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


def command(stage, argv, *, timeout, max_size=2 * 1024 * 1024, **kwargs):
    # Only allowlisted classification escapes; raw CLI output can contain
    # signed redirect URLs or tokens. Keep the original status in this error.
    try:
        result = subprocess.run(argv, check=False, capture_output=True, timeout=timeout, **kwargs)
    except subprocess.TimeoutExpired as exc:
        raise ReviewRejected(stage + ": timed-out") from exc
    except OSError as exc:
        raise ReviewRejected(stage + ": process-unavailable") from exc
    if result.returncode != 0:
        tail = result.stderr[-4096:].decode("utf-8", "replace")
        status = re.search(r"(?i)(?:HTTP(?:/[0-9.]+)?[ :]+|status(?: code)?[ :]+)([45][0-9][0-9])\b", tail)
        if status:
            category = "http-" + status.group(1)
        elif re.search(r"(?i)no such file|not found|file exists", tail) and stage=="root-receipt-write":
            category = "filesystem-path-conflict"
        elif re.search(r"(?i)not allowed|permission denied|password is required", tail):
            category = "permission-denied"
        elif re.search(r"(?i)tls|certificate|x509", tail):
            category = "tls-verification"
        elif re.search(r"(?i)connection (?:refused|reset)|network is unreachable|no such host", tail):
            category = "connection-failed"
        else:
            category = "details-unavailable"
        raise ReviewRejected(f"{stage}: exit={result.returncode} category={category}")
    if len(result.stdout) > max_size:
        raise ReviewRejected(stage + ": response-too-large")
    return result.stdout


def api(stage, path, max_size=2 * 1024 * 1024):
    raw = command(stage, ["gh", "api", f"repos/{REPO}/{path}"], timeout=20, max_size=max_size)
    try:
        return json.loads(raw, object_pairs_hook=strict_object)
    except (UnicodeError, ValueError) as exc:
        raise ReviewRejected(stage + ": invalid-json-response") from exc


def contents(key, commit):
    info = api("review-"+key+"-fetch", f"contents/{FILES[key]}?ref={commit}")
    if (info.get("type") != "file" or info.get("path") != FILES[key]
            or info.get("encoding") != "base64" or not HEX.fullmatch(info.get("sha", ""))):
        raise ReviewRejected("unexpected-github-review-content")
    payload = base64.b64decode("".join(info["content"].split()), validate=True)
    return payload, info["sha"]


def normalize_sanitized_job_log(raw: bytes, expected_job: str) -> bytes:
    # gh run view --job --log intentionally sanitizes terminal controls.
    # Remove only its known job/step decorations; retain every timestamped
    # evidence payload, including duplicates for the exact proof to reject.
    expected_prefix = expected_job.encode("ascii")
    stamp = re.compile(rb"^20[0-9]{2}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:[.][0-9]+)?Z[ ]")
    lines = []
    for line in raw.split(b"\n"):
        if not line:
            continue
        parts = line.split(b"\t", 2)
        if len(parts) != 3 or parts[0] != expected_prefix:
            raise ReviewRejected("evidence-job-log-download: unexpected-job-prefix")
        if stamp.match(parts[2]):
            lines.append(parts[2])
    if not lines:
        raise ReviewRejected("evidence-job-log-download: no-timestamped-entries")
    return b"\n".join(lines) + b"\n"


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
    run = api("review-run-fetch", f"actions/runs/{run_id}")
    decisions = api("owner-decision-fetch", f"actions/runs/{run_id}/approvals")
    source = api("reviewed-source-fetch", f"git/commits/{candidate}")
    metadata = api("registered-workflow-fetch", f"actions/workflows/{workflow_id}")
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
    capture = api("evidence-run-fetch", f"actions/runs/{expected['evidenceRunId']}")
    job = api("evidence-job-fetch", f"actions/jobs/{evidence_job}")
    sanitized = command("evidence-job-log-download",
                        ["gh","run","view","--repo",REPO,"--job",str(evidence_job),"--log"],
                        timeout=35, max_size=2*1024*1024,
                        env={**os.environ,"GH_DEBUG":"","GH_FORCE_TTY":"","NO_COLOR":"1"})
    reviewed_routes = {
        49944789186: "verify-requalification-evidence.py",
        49952143380: "verify-aws-requalification-evidence.py",
    }
    if expected["evidenceRunId"] in reviewed_routes:
        requal_path = Path(__file__).with_name(reviewed_routes[expected["evidenceRunId"]])
        requal_spec = importlib.util.spec_from_file_location("requalification_evidence", requal_path)
        requal = importlib.util.module_from_spec(requal_spec)
        requal_spec.loader.exec_module(requal)
        registered = api("requalification-workflow-file-fetch", f"contents/{requal.WORKFLOW}?ref={requal.WORKFLOW_HEAD}")
        encoded = registered.get("content", "")
        if (registered.get("encoding") != "base64" or not isinstance(encoded, str)
                or len(encoded) > 100000):
            raise ReviewRejected("requalification-workflow-file-invalid")
        try:
            workflow_bytes = base64.b64decode("".join(encoded.splitlines()), validate=True)
        except ValueError as exc:
            raise ReviewRejected("requalification-workflow-file-invalid") from exc
        artifact = api("requalification-artifact-fetch", f"actions/artifacts/{requal.ARTIFACT}")
        approval_decisions = api("requalification-owner-decision-fetch", f"actions/runs/{requal.RUN}/approvals")
        logs = normalize_sanitized_job_log(sanitized, expected_job="media")
        if not requal.prove(run=capture,job=job,logs=logs,repo=REPO,
                            evidence_run=expected["evidenceRunId"],evidence_attempt=expected["evidenceAttempt"],
                            evidence_head=evidence_head,evidence_job=evidence_job,candidate=candidate,
                            candidate_tree=tree,image=worker["image"],kernel=worker["kernel"],bundle=bundle,
                            workflow_bytes=workflow_bytes,artifact=artifact,approval_decisions=approval_decisions):
            raise ReviewRejected("requalification-evidence-refused")
    else:
        logs = normalize_sanitized_job_log(sanitized, expected_job="browser")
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
        print(f"Verified protected Media profile {identity}; kernel={worker['kernel']}.", flush=True)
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
    print("Verified all profile proofs; writing root-owned Media receipt.", flush=True)
    command("root-receipt-write", ["/usr/bin/sudo","-n","/bin/bash","-c",shell],
            input=data,env={**os.environ,**NO_TOKEN},timeout=8,max_size=4096)
    print("Media reference authorization verified: exact GitHub decisions and source-bound bundles.", flush=True)


if __name__ == "__main__":
    try:
        main()
    except (ReviewRejected, ValueError, KeyError, OSError, subprocess.SubprocessError) as exc:
        reason = str(exc) if isinstance(exc, ReviewRejected) else type(exc).__name__
        print(f"::error::Media review authorization failed: {reason}", file=sys.stderr)
        raise SystemExit(2) from None
