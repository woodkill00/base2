"""Run the locked frontend install and keep a safe first-failure receipt."""
import argparse
from collections import deque
import json
import os
from pathlib import Path
import re
import subprocess
import sys

PATTERNS = (
    ("lockfile-out-of-sync", r"can only install packages when.*(?:lock|sync)|package(?:-lock)?\.json.*(?:out of sync|in sync)|missing: .*from lock file"),
    ("dependency-resolution-conflict", r"unable to resolve dependency tree|conflicting peer dependency|\beresolve\b"),
    ("npm-internal-type-error", r"cannot (?:read|set) properties of (?:undefined|null)|\btypeerror\b"),
    ("registry-authentication-rejected", r"\be(?:401|403)\b|(?:401 unauthorized|403 forbidden)"),
    ("network-unavailable-or-timeout", r"\b(?:econnreset|etimedout|eai_again|enotfound|econnrefused)\b"),
    ("integrity-check-failed", r"\beintegrity\b|integrity checksum failed"),
    ("filesystem-permission-denied", r"\b(?:eacces|eperm)\b|permission denied"),
    ("disk-space-exhausted", r"\benospc\b|no space left on device"),
    ("package-version-not-available", r"\betarget\b|no matching version found"),
    ("install-script-failed", r"command failed|lifecycle script"),
)
ERROR_CODE = re.compile(r"^npm (?:error|ERR!) (?:code|errno) ([A-Z0-9_-]{1,25})\s*$", re.M)


def install(receipt: Path):
    cmd = ["npm", "ci", "--prefix", "react-app", "--legacy-peer-deps"]
    try:
        with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as child:
            tail = deque(maxlen=16)
            prefix = []
            blocks = 0
            while True:
                data = child.stdout.read(4096)
                if not data:
                    break
                blocks += 1
                if len(prefix) < 16:
                    prefix.append(data)
                tail.append(data)
            result = child.wait()
        status = result if result >= 0 else min(255, 128 - result)
        samples = [b"".join(prefix), b"".join(tail)]
        sample = "\n".join(p.decode("utf-8", "replace") for p in samples)
        reasons = [name for name, pattern in PATTERNS if re.search(pattern, sample, re.I)]
        codes = sorted(set(ERROR_CODE.findall(sample)))[:5]
        reason = reasons[0] if reasons else "unclassified-npm-failure"
        sampled = blocks > 32
    except OSError:
        status, reason, codes, sampled = 127, "npm-launch-failed", [], False
    row = dict(stage="frontend-dependencies", outcome="failed" if status else "passed", exit=status,
               reason=reason if status else None, npmCodes=codes if status else [], diagnosticsSampled=sampled)
    # Print safe evidence first. Never expose raw npm logs or credentials.
    print(json.dumps(row, sort_keys=True), flush=True)
    if status:
        print(f"::error::Frontend dependency install failed: {reason}; npm exit {status}. Browser and build not started.", flush=True)
    try:
        receipt.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with receipt.open("x", encoding="ascii") as out:
            json.dump(row, out, sort_keys=True)
            out.write("\n")
    except OSError:
        print("::error::Frontend dependency receipt could not be saved; original npm result is in the job log.", flush=True)
        return status or 2
    return status


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--receipt", type=Path, required=True)
    raise SystemExit(install(p.parse_args().receipt))
