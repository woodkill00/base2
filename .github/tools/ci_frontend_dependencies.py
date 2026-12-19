"""Run the locked frontend install and keep a safe first-failure receipt."""
import argparse
from collections import deque
import json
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


# Treat npm output as untrusted. Only these protocol codes may leave the pipe.
SAFE_CODES = frozenset("E401 E403 E404 EACCES EAGAIN ECONNREFUSED ECONNRESET EEXIST EILSEQ EINTEGRITY EINVAL EISDIR ELOOP ENOENT ENOSPC ENOTDIR ENOTEMPTY ENOTFOUND EPERM EPIPE EPROTO ERESOLVE ETARGET ETIMEDOUT EUSAGE EBADENGINE EBADPLATFORM ELOCKVERIFY ELIFECYCLE EAI_AGAIN UNKNOWN_NPM_ERROR_CODE".split())
BASE_REASONS = frozenset(name for name, _ in PATTERNS) | {"unclassified-npm-failure"}
OTHER_REASONS = {"npm-launch-failed", "npm-diagnostics-unavailable", "npm-interrupted-or-timed-out"}


def summarize(stream):
    tail = deque(maxlen=16)
    prefix = []
    blocks = 0
    for data in iter(lambda: stream.read(4096), b""):
        blocks += 1
        if len(prefix) < 16:
            prefix.append(data)
        tail.append(data)
    sample = "\n".join(x.decode("utf-8", "replace") for x in (b"".join(prefix), b"".join(tail)))
    reasons = [name for name, pattern in PATTERNS if re.search(pattern, sample, re.I)]
    codes = {v if v in SAFE_CODES else "UNKNOWN_NPM_ERROR_CODE" for v in ERROR_CODE.findall(sample)}
    return dict(reason=reasons[0] if reasons else "unclassified-npm-failure",
                npmCodes=sorted(codes)[:5], diagnosticsSampled=blocks > 32)


def write_private(path, row):
    path = path.absolute()
    if path.resolve() != path:
        raise OSError("unsafe receipt path")
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with path.open("x", encoding="ascii") as handle:
        json.dump(row, handle, sort_keys=True)
        handle.write("\n")


def safe_object(path):
    path = path.absolute()
    if path.resolve() != path or not path.is_file():
        raise ValueError("unsafe receipt path")
    with path.open("rb") as handle:
        data = handle.read(2049)
    if not 0 < len(data) <= 2048:
        raise ValueError("receipt size")
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("duplicate receipt key")
            result[key] = value
        return result
    value = json.loads(data, object_pairs_hook=pairs)
    if not isinstance(value, dict):
        raise ValueError("receipt type")
    return value


def validate_fields(row, *, final=False):
    keys = {"reason", "npmCodes", "diagnosticsSampled"}
    if final:
        keys |= {"stage", "outcome", "exit"}
    if set(row) != keys:
        raise ValueError("receipt fields")
    reasons = BASE_REASONS | OTHER_REASONS | {None} if final else BASE_REASONS
    codes = row["npmCodes"]
    if (row["reason"] not in reasons or type(codes) is not list or len(codes) > 5
            or any(not isinstance(v, str) or v not in SAFE_CODES for v in codes)
            or codes != sorted(set(codes)) or type(row["diagnosticsSampled"]) is not bool):
        raise ValueError("receipt value")
    if final:
        if (row["stage"] != "frontend-dependencies" or row["outcome"] not in {"passed", "failed"}
                or type(row["exit"]) is not int or not 0 <= row["exit"] <= 255
                or (row["outcome"] == "passed" and (row["exit"] != 0 or row["reason"] is not None or codes))
                or (row["outcome"] == "failed" and (row["reason"] is None or
                        (row["exit"] == 0 and row["reason"] != "npm-diagnostics-unavailable")))):
            raise ValueError("receipt outcome")


def emit(receipt, status, classified, evidence_failed=False):
    row = dict(stage="frontend-dependencies", outcome="failed" if status or evidence_failed else "passed", exit=status,
               reason=classified["reason"] if status or evidence_failed else None,
               npmCodes=classified["npmCodes"] if status else [],
               diagnosticsSampled=classified["diagnosticsSampled"])
    print(json.dumps(row, sort_keys=True), flush=True)
    if status or evidence_failed:
        print(f"::error::Frontend dependency step failed: {row['reason']}; npm exit {status}. Browser and build not started.", flush=True)
    try:
        write_private(receipt, row)
    except OSError:
        print("::error::Frontend dependency receipt could not be saved; original npm result is in the job log.", flush=True)
        return status or 2
    return status or (2 if evidence_failed else 0)


def finalize(receipt, capture, status, collector):
    try:
        if collector:
            raise ValueError("collector failed")
        sample = safe_object(capture)
        validate_fields(sample)
    except (OSError, ValueError, TypeError):
        return emit(receipt, status, dict(reason="npm-diagnostics-unavailable", npmCodes=[], diagnosticsSampled=False),
                    evidence_failed=True)
    if sample["reason"] == "unclassified-npm-failure":
        if status in {126, 127}:
            sample["reason"] = "npm-launch-failed"
        elif status in {137, 143}:
            sample["reason"] = "npm-interrupted-or-timed-out"
    return emit(receipt, status, sample)


def install(receipt):
    """Compatibility entry point for older consumers; new jobs invoke npm literally."""
    cmd = ["npm", "ci", "--prefix", "react-app", "--legacy-peer-deps"]
    try:
        with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as child:
            sample = summarize(child.stdout)
            result = child.wait()
        status = result if result >= 0 else min(255, 128 - result)
    except OSError:
        status, sample = 127, dict(reason="npm-launch-failed", npmCodes=[], diagnosticsSampled=False)
    return emit(receipt, status, sample)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--receipt", type=Path)
    action = p.add_mutually_exclusive_group()
    action.add_argument("--capture", type=Path)
    action.add_argument("--finalize", type=Path)
    action.add_argument("--render-summary", type=Path)
    p.add_argument("--npm-exit", type=int)
    p.add_argument("--collector-exit", type=int)
    args = p.parse_args()
    if args.capture:
        if args.receipt is not None or args.npm_exit is not None or args.collector_exit is not None:
            p.error("invalid capture arguments")
        # Drain even if the sanitized file cannot be written; never shorten npm's pipe.
        sample = summarize(sys.stdin.buffer)
        try:
            write_private(args.capture, sample)
        except OSError:
            return 2
        return 0
    if args.render_summary:
        if args.receipt is not None or args.npm_exit is not None or args.collector_exit is not None:
            p.error("invalid summary arguments")
        try:
            row = safe_object(args.render_summary)
            validate_fields(row, final=True)
        except (OSError, ValueError, TypeError):
            return 2
        codes = ", ".join(row["npmCodes"]) or "none"
        sampling = "yes" if row["diagnosticsSampled"] else "no"
        reason = row["reason"] or "none"
        print(f"\nFrontend dependency install: {row['outcome']}; npm exit {row['exit']}; "
              f"category {reason}; codes {codes}; bounded sampling {sampling}.")
        return 0
    if not args.receipt:
        p.error("receipt required")
    if args.finalize:
        if args.npm_exit is None or args.collector_exit is None or not (0 <= args.npm_exit <= 255 and 0 <= args.collector_exit <= 255):
            p.error("valid npm/collector statuses required")
        return finalize(args.receipt, args.finalize, args.npm_exit, args.collector_exit)
    if args.npm_exit is not None or args.collector_exit is not None:
        p.error("unexpected statuses")
    return install(args.receipt)


if __name__ == "__main__":
    raise SystemExit(main())
