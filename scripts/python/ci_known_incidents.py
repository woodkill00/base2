"""Read-only Base2 incident advice; never executes a proposed test or changes a verdict."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

from .ci_evidence import SHA, uint


CATALOG = "scripts/config/ci-known-incidents.json"
LIMIT = 64 * 1024
SOURCE = {"run","attempt","job","head","profile","scope","evidenceClass"}
FIELDS = {"id","source","finding","state","fixCommit","checkPaths","regression","existingGate"}


def check(condition):
    if not condition:
        raise ValueError("invalid incident input")


def unique(pairs):
    result = dict(pairs)
    check(len(result) == len(pairs))
    return result


def decode(raw):
    check(0 < len(raw) <= LIMIT)
    return json.loads(raw, object_pairs_hook=unique)


def digest_id(value):
    return type(value) is str and SHA.fullmatch(value)


def safe_path(path):
    return (type(path) is str and len(path) <= 150 and not path.startswith("/")
            and ":" not in path and all(part not in ("","","..",".") for part in path.split("/")))


def git(repo, *args):
    env = {"PATH": os.environ.get("PATH", os.defpath), "LC_ALL": "C",
           "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
           "GIT_TERMINAL_PROMPT": "0", "GIT_NO_LAZY_FETCH": "1"}
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, timeout=10, env=env)


def require_commit(repo, sha):
    check(digest_id(sha))
    check(git(repo, "cat-file", "-t", sha).stdout == b"commit\n")


def catalog(repo, ref):
    require_commit(repo, ref)
    p = git(repo, "cat-file", "blob", f"{ref}:{CATALOG}")
    check(p.returncode == 0)
    data = decode(p.stdout)
    check(type(data.get("schemaVersion")) is int and data["schemaVersion"] == 1
          and type(data.get("incidents")) is list and 0 < len(data["incidents"]) <= 100)
    return data["incidents"]


def assess(repo, candidate, rows, observed):
    require_commit(repo, candidate)
    check(type(observed) is dict and set(observed) == SOURCE and digest_id(observed["head"]))
    for k in ("run","attempt","job"):
        check(type(observed[k]) is int)
        uint(observed[k])
    seen = set()
    for row in rows:
        src = row.get("source")
        ident = row.get("id")
        check(set(row)==FIELDS and type(src) is dict and set(src)==SOURCE and digest_id(src["head"])
              and type(ident) is str and ident not in seen and 0 < len(ident) <= 80
              and type(row["checkPaths"]) is list and len(row["checkPaths"]) < 12
              and safe_path(row["regression"]) and all(safe_path(p) for p in row["checkPaths"]))
        for k in ("run","attempt","job"):
            check(type(src[k]) is int)
            uint(src[k])
        seen.add(ident)
    matches = [r for r in rows if r["source"] == observed]
    if len(matches) != 1:
        # The caller's repair ledger owns durable persistence. A matching step
        # name or a human-readable message is deliberately not proof of cause.
        return {"status":"unclassified","nextAction":"record-regression-with-source-proof",
                "releaseProven":False,"rerunAuthorized":False}
    row, = matches
    fix = row["fixCommit"]
    ancestry = "no-declared-fix"
    if fix is not None:
        check(digest_id(fix) and bool(row["checkPaths"]))
        if git(repo, "cat-file", "-t", fix).stdout != b"commit\n":
            ancestry = "fix-unavailable"
        else:
            relation = git(repo, "merge-base", "--is-ancestor", fix, candidate).returncode
            ancestry = "not-ancestor" if relation == 1 else "ancestry-unavailable"
            if relation == 0:
                inputs = git(repo, "diff", "--quiet", "--no-ext-diff", "--no-textconv", fix, candidate, "--", *row["checkPaths"]).returncode
                ancestry = ("ancestor-and-guard-inputs-unchanged" if inputs == 0 else
                            "ancestor-but-guard-inputs-changed" if inputs == 1 else "guard-inputs-unavailable")
    regression = row["regression"]
    file_check = git(repo, "cat-file", "-t", f"{candidate}:{regression}")
    present = file_check.returncode == 0 and file_check.stdout == b"blob\n"
    next_step = (
        "verify-existing-regression-before-any-rerun"
        if ancestry == "ancestor-and-guard-inputs-unchanged" and present else
        "review-existing-fix-before-any-rerun"
        if fix is not None else "obtain-exact-missing-evidence"
    )
    return {"status":"known-incident","id":row["id"],"caseState":row["state"],"fixAncestry":ancestry,
            "regressionPath":regression,"regressionPresent":present,"existingGate":row["existingGate"],
            "releaseProven":False,"rerunAuthorized":False,"nextAction":next_step}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("observation", type=Path, help="Bounded sanitized evidence identity only")
    p.add_argument("--repo", type=Path, required=True)
    p.add_argument("--catalog-ref", required=True, help="Full commit from separately trusted review, not PR HEAD")
    p.add_argument("--candidate", required=True, help="Exact commit to check, without checking it out")
    a = p.parse_args()
    try:
        with a.observation.open("rb") as f:
            observed = decode(f.read(LIMIT + 1))
        result = assess(a.repo,a.candidate,catalog(a.repo,a.catalog_ref),observed)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError, subprocess.SubprocessError):
        print('{"status":"incomplete","releaseProven":false,"rerunAuthorized":false}')
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
