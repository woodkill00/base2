"""Validate GitHub review provenance for one exact Media metadata bundle.

Inputs come from the protected workflow's read-only GitHub API calls. This
module does not obtain a user's approval, write reference files, or report
a native browser verdict.
"""
from __future__ import annotations

import hashlib
import json
import re

REPO = "woodkill00/base2"
REPO_ID = 1101624274
OWNER_ID = 43331523
ENV_NAME = "base2-media-reference-review"
ENV_ID = 30904031875
REVIEW_BRANCH = "base2-media-reference-approval"
REVIEW_WORKFLOW = ".github/workflows/base2-media-reference-admit.yml"
PURPOSE = "media-reference-metadata-only"
FIELDS = {"purpose", "candidateCommit", "candidateTree", "evidenceRunId",
          "evidenceAttempt", "bundleSha256"}
GIT = re.compile(r"[a-f0-9]{40}")
SHA = re.compile(r"[a-f0-9]{64}")


class ReviewRejected(ValueError):
    pass


def require(condition, reason):
    if not condition:
        raise ReviewRejected(reason)


def positive_id(value):
    return type(value) is int and 0 < value < 2**63


def fullmatch(pattern, value):
    return isinstance(value, str) and bool(pattern.fullmatch(value))


def strict_object(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "duplicate-request-key")
    return obj


def authorize(*, bundle: bytes, expected_candidate: dict, request_bytes: bytes,
              request_git_blob: str, run: dict, decisions: list, source_commit: dict,
              expected_run_id: int, expected_review_head: str, expected_workflow_id: int):
    """Return scoped approval evidence, not an approval file or a gate bypass."""
    require(0 < len(request_bytes) <= 4096 and 0 < len(bundle) <= 1024 * 1024,
            "request-or-bundle-size")
    require(fullmatch(GIT, expected_review_head) and positive_id(expected_run_id)
            and positive_id(expected_workflow_id), "untrusted-expected-id")
    # GitHub Contents metadata SHA binds the exact request bytes retrieved from
    # the immutable review head, without trusting the PR's worktree.
    object_id = hashlib.sha1(b"blob " + str(len(request_bytes)).encode() + b"\0" + request_bytes,
                             usedforsecurity=False).hexdigest()
    require(object_id == request_git_blob, "review-request-blob-mismatch")
    try:
        req = json.loads(request_bytes, object_pairs_hook=strict_object)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ReviewRejected("invalid-review-request-json") from exc
    require(isinstance(req, dict) and set(req) == FIELDS and req["purpose"] == PURPOSE,
            "unexpected-review-request-shape")
    require(all(fullmatch(GIT, req[key]) for key in ("candidateCommit", "candidateTree"))
            and fullmatch(SHA, req["bundleSha256"])
            and positive_id(req["evidenceRunId"]) and positive_id(req["evidenceAttempt"]),
            "invalid-candidate-or-evidence-identity")
    require({k: req[k] for k in ("candidateCommit", "candidateTree", "evidenceRunId", "evidenceAttempt")}
            == expected_candidate, "candidate-or-evidence-mismatch")
    require(hashlib.sha256(bundle).hexdigest() == req["bundleSha256"], "unreviewed-bundle")
    require(source_commit.get("sha") == req["candidateCommit"]
            and (source_commit.get("tree") or {}).get("sha") == req["candidateTree"],
            "candidate-commit-tree-mismatch")
    require(run.get("id") == expected_run_id and run.get("run_attempt") == 1
            and run.get("workflow_id") == expected_workflow_id and run.get("path") == REVIEW_WORKFLOW
            and run.get("head_sha") == expected_review_head and run.get("head_branch") == REVIEW_BRANCH
            and run.get("event") == "push" and run.get("status") == "completed"
            and run.get("conclusion") == "success", "unexpected-review-run")
    for key in ("repository", "head_repository"):
        repo = run.get(key) or {}
        require(repo.get("full_name") == REPO and repo.get("id") == REPO_ID,
                "unexpected-review-repository")
    matches = [item for item in decisions if any(
        env.get("name") == ENV_NAME and env.get("id") == ENV_ID
        for env in item.get("environments", [])
    )]
    require(len(matches) == 1, "missing-or-ambiguous-approval")
    match = matches[0]
    actor = match.get("user") or {}
    require(match.get("state") == "approved" and actor.get("id") == OWNER_ID
            and actor.get("type") == "User", "reviewer-not-authorized")
    return dict(req, approvalRunId=expected_run_id, approvalAttempt=1,
                approvalHeadSha=expected_review_head, approvalEnvironmentId=ENV_ID,
                reviewerId=OWNER_ID, requestBlob=request_git_blob)
