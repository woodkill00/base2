"""Preflight for stock Ubuntu 24.04 release jobs, before consuming a worker."""
import json
from pathlib import Path
import re

EXPECTED = {"7.0.0-1020-azure", "7.0.0-1018-aws"}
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
            if (worker["os"], worker["osVersion"], worker["architecture"], worker["image"]) != (
                    "ubuntu", "24.04", "x86_64", "20261129.29.1"):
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
            by_kernel[kernel] = (key, identity)
        except (KeyError, TypeError):
            return "invalid-profile"
    if EXPECTED != by_kernel.keys():
        missing = EXPECTED - by_kernel.keys()
        return "missing-current-" + "-".join(k.rsplit("-",1)[-1] for k in sorted(missing))
    a,b=by_kernel.values()
    if a[0]!=b[0]:
        return "different-reviewed-source"
    if a[1]==b[1] or a[1][6]==b[1][6]:
        return "runner-evidence-reused"
    return None

if __name__ == "__main__":
    try:
        p=Path(".github/media-reference-release/authorization.json")
        if p.is_symlink() or not 0 < p.stat().st_size <= 32768:
            raise ValueError()
        result=coverage(json.loads(p.read_bytes()))
    except (OSError, ValueError):
        result="invalid-or-missing-catalog"
    if result:
        print(f"::error::Stock Ubuntu visual runner coverage blocked: {result}. No dependency or browser setup started.")
        raise SystemExit(2)
    print("Both stock Ubuntu 24.04 worker profiles have distinct receipts for the same reviewed source.")
