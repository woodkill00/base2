"""Preflight for stock Ubuntu 24.04 release jobs, before consuming a worker."""
import argparse
import json
from pathlib import Path
import re
import subprocess

from visual_runner_route import PROFILES, classify

EXPECTED = {kernel for (_, kernel) in PROFILES}
SOURCE_KEYS = ("candidateCommit", "candidateTree")
REVIEW_KEYS = ("approvalRunId", "approvalWorkflowId", "approvalHeadSha", "bundleSha256",
               "evidenceRunId", "evidenceAttempt", "evidenceJobId", "evidenceHeadSha")
SHA = re.compile(r"[0-9a-f]{40}")

def coverage(catalog):
    if not isinstance(catalog, dict) or catalog.get("schemaVersion") != 1:
        return "invalid-catalog"
    profiles = catalog.get("profiles")
    if not isinstance(profiles, list):
        return "invalid-profiles"
    by_kernel = {}
    for profile in profiles:
        try:
            worker, review = profile["worker"], profile["authorization"]
            if worker.get("kernel") in EXPECTED and classify(worker) is None:
                return "unqualified-runner-profile"
            kernel = worker["kernel"]
            if kernel not in EXPECTED or kernel in by_kernel:
                return "unexpected-or-duplicate-profile"
            key = tuple(review[k] for k in SOURCE_KEYS)
            if not all(isinstance(x, str) and SHA.fullmatch(x) for x in key):
                return "invalid-reviewed-source"
            identity = tuple(review[k] for k in REVIEW_KEYS)
            if any(not isinstance(x, (int, str)) or type(x) is bool or not x for x in identity):
                return "invalid-runner-evidence"
            by_kernel[kernel] = (key, tuple(str(x) for x in identity))
        except (KeyError, TypeError):
            return "invalid-profile"
    if EXPECTED != by_kernel.keys():
        missing = EXPECTED - by_kernel.keys()
        return "missing-current-" + "-".join(k.rsplit("-",1)[-1] for k in sorted(missing))
    a,b=by_kernel.values()
    if a[0]!=b[0]:
        return "different-reviewed-source"
    # Keep these dimensions identical to the protected action's seal rules.
    distinct=("approvalRunId","approvalHeadSha","bundleSha256","evidenceRunId","evidenceJobId")
    if any(a[1][REVIEW_KEYS.index(key)]==b[1][REVIEW_KEYS.index(key)] for key in distinct):
        return "runner-evidence-reused"
    return None

def handoff(catalog, root, head):
    """Check reuse against the exact source inputs, before protected installation."""
    reason = coverage(catalog)
    if reason:
        return reason
    if not isinstance(head,str) or not SHA.fullmatch(head):
        return "invalid-release-head"
    def git(*args):
        return subprocess.check_output(["git",*args],cwd=root,text=True,timeout=12,
                                       stderr=subprocess.DEVNULL).strip()
    try:
        review=catalog["profiles"][0]["authorization"]
        source,tree=(review[k] for k in SOURCE_KEYS)
        if git("rev-parse","HEAD")!=head or git("rev-parse","--is-shallow-repository")!="false":
            return "release-history-incomplete"
        if git("rev-parse",f"{source}^{{tree}}")!=tree:
            return "review-source-tree-mismatch"
        git("merge-base","--is-ancestor",source,head)
    except (OSError,subprocess.SubprocessError):
        return "review-source-is-not-available-ancestor"
    try:
        from visual_fix_preflight import Blobs,dependency_hash
        with Blobs(root) as blobs:
            if dependency_hash(root,source,blobs)[0]!=dependency_hash(root,head,blobs)[0]:
                return "review-visual-inputs-changed"
    except (OSError,ValueError,subprocess.SubprocessError,KeyError):
        return "review-visual-inputs-unavailable"
    return None


if __name__ == "__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--head",required=True)
    args=cli.parse_args()
    try:
        p=Path(".github/media-reference-release/authorization.json")
        if p.is_symlink() or not 0 < p.stat().st_size <= 32768:
            raise ValueError()
        result=handoff(json.loads(p.read_bytes()),Path.cwd(),args.head)
    except (OSError, ValueError):
        result="invalid-or-missing-catalog"
    if result:
        print(f"::error::Stock Ubuntu visual runner coverage blocked: {result}. No dependency or browser setup started.")
        raise SystemExit(2)
    print("Both stock Ubuntu 24.04 worker profiles have distinct receipts for the same reviewed source.")
