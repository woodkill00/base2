"""Extract only fixed Media launcher blobs from an already-authorized base SHA.

Run this file from the approved workflow revision, not from the candidate.
This does not install anything, authorize a SHA, or elevate privileges.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path

PLANS = {"media-native-launcher": ("100755", 0o700),
         "media-native-guard.cjs": ("100644", 0o600)}
HEX = re.compile(r"[0-9a-f]{40}")
BLOB_LIMIT = 64 * 1024


class Rejected(ValueError):
    pass


def git(repo: Path, *args: str) -> bytes:
    try:
        return subprocess.run(["/usr/bin/git", "--no-replace-objects", "-C", str(repo), *args],
                              env={"PATH": "/usr/bin:/bin", "LC_ALL": "C",
                                   "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null"},
                              check=True, capture_output=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        raise Rejected("protected-git-read-failed") from exc


def read_sources(repo: Path, approved_base: str) -> dict[str, bytes]:
    if not HEX.fullmatch(approved_base) or git(repo, "cat-file", "-t", approved_base) != b"commit\n":
        raise Rejected("base-sha-not-exact-commit")
    result = {}
    for name, (mode, _) in PLANS.items():
        path = f".github/release-tools/{name}"
        record = git(repo, "ls-tree", "-z", approved_base, "--", path)
        match = re.fullmatch(rb"(100644|100755) blob ([0-9a-f]{40})\t([^\0]+)\0", record)
        if not match or match[1].decode() != mode or match[3].decode() != path:
            raise Rejected(f"protected-file-missing-or-wrong-mode:{name}")
        oid = match[2].decode()
        size = int(git(repo, "cat-file", "-s", oid))
        if not 0 < size <= BLOB_LIMIT:
            raise Rejected(f"protected-file-size-invalid:{name}")
        data = git(repo, "cat-file", "blob", oid)
        if len(data) != size:
            raise Rejected(f"protected-file-read-size-mismatch:{name}")
        result[name] = data
    return result


def stage(repo: Path, approved_base: str, output: Path) -> dict:
    sources = read_sources(repo, approved_base)
    if not output.is_absolute() or output.parent.resolve() != output.parent:
        raise Rejected("staging-parent-not-canonical")
    output.mkdir(mode=0o700)
    for name, data in sources.items():
        fd = os.open(output / name, os.O_EXCL | os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW,
                     PLANS[name][1])
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
    return {"stage": "protected-source", "base": approved_base,
            "sha256": {name: hashlib.sha256(data).hexdigest() for name, data in sources.items()}}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--base-sha", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        result = stage(args.repo, args.base_sha, args.output)
    except (OSError, Rejected) as exc:
        reason = str(exc) if isinstance(exc, Rejected) else f"filesystem-errno-{exc.errno}"
        print(json.dumps({"stage": "protected-source", "status": "failed", "reason": reason}))
        raise SystemExit(2) from None
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
