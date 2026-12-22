"""Bound a single evidence-transport fallback without retrying security work."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat

MAX_BYTES = 1024 * 1024
DIGEST = re.compile(r"[0-9a-f]{64}\Z")
ARTIFACT_ID = re.compile(r"[1-9][0-9]{0,19}\Z")


def fingerprint(folder, scanner):
    """Hash precisely the expected public projections, never their raw content."""
    if folder.is_symlink() or not folder.is_dir():
        raise ValueError("evidence-input-directory-invalid")
    names = ("summary.json", "scanner.json") if scanner else ("summary.json",)
    digest = hashlib.sha256()
    for name in names:
        with os.fdopen(os.open(folder / name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise ValueError("evidence-input-not-regular")
            data = stream.read(MAX_BYTES + 1)
        if not data or len(data) > MAX_BYTES:
            raise ValueError("evidence-input-size-invalid")
        # The existing projection writer supplies bounded JSON objects, not arbitrary files.
        if not isinstance(json.loads(data), dict):
            raise ValueError("evidence-input-json-invalid")
        digest.update(name.encode("ascii") + b"\0" + hashlib.sha256(data).digest())
    return digest.hexdigest()


def accepted_artifact(env, prefix):
    if env.get(prefix + "_OUTCOME") != "success":
        return None
    artifact_id = env.get(prefix + "_ID", "")
    digest = env.get(prefix + "_DIGEST", "")
    if not ARTIFACT_ID.fullmatch(artifact_id) or not DIGEST.fullmatch(digest):
        return None
    return {"artifactId": int(artifact_id), "artifactDigest": digest}


def verify(folder, scanner, env):
    expected = env.get("INPUT_HASH", "")
    if not DIGEST.fullmatch(expected) or fingerprint(folder, scanner) != expected:
        raise ValueError("evidence-input-changed-or-unbound")
    first = accepted_artifact(env, "FIRST")
    retry = accepted_artifact(env, "RETRY")
    if first:
        if env.get("RETRY_OUTCOME") not in ("", "skipped", None):
            raise ValueError("unexpected-evidence-retry")
        artifact = first
        transport = "primary"
    elif retry:
        artifact = retry
        transport = "retry"
    else:
        raise ValueError("supplemental-evidence-not-retained")
    return {**artifact, "transport": transport, "inputHash": expected}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("snapshot", "verify"))
    parser.add_argument("--scanner", action="store_true")
    args = parser.parse_args()
    try:
        folder = Path(os.environ["RUNNER_TEMP"]) / "security-evidence"
        if args.mode == "snapshot":
            value = fingerprint(folder, args.scanner)
            with open(os.environ["GITHUB_OUTPUT"], "a", encoding="ascii") as out:
                out.write("input-hash=" + value + "\n")
        else:
            print(json.dumps(verify(folder, args.scanner, os.environ), sort_keys=True))
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        # No paths, source content, credentials, or untrusted diagnostic text.
        print("::error::Supplemental security evidence input or transport receipt invalid")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
