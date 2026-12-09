"""Collect a bounded safe receipt while running one existing isolated Compose command."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import os
from pathlib import Path
import selectors
import stat
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
if __package__ in {None, ""}:
    sys.path.insert(0, str(ROOT))

from scripts.python.compose_start_evidence import LIMIT, receipt
from scripts.python.release_process_evidence import identity

WARN = "Isolated Compose operation evidence unavailable; see the native step outcome."
OPERATIONS = {"initial-cleanup", "start", "final-cleanup"}


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def source_binding():
    def git(*args):
        return subprocess.check_output(
            ["git", "-C", str(ROOT), *args], stderr=subprocess.DEVNULL, timeout=5, text=True
        ).strip()
    return identity(git("rev-parse", "HEAD"), git("rev-parse", "HEAD^{tree}"),
                    int(os.environ["GITHUB_RUN_ID"]), int(os.environ["GITHUB_RUN_ATTEMPT"]))


def stream_command(command):
    """Drain both streams without exposing raw provider output; keep only a bounded tail."""
    out = bytearray()
    try:
        with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
            with selectors.DefaultSelector() as selected:
                selected.register(proc.stdout, selectors.EVENT_READ)
                selected.register(proc.stderr, selectors.EVENT_READ)
                while selected.get_map():
                    for key, _ in selected.select():
                        data = os.read(key.fileobj.fileno(), 16384)
                        if not data:
                            selected.unregister(key.fileobj)
                            continue
                        out.extend(data)
                        if len(out) > LIMIT:
                            del out[:-LIMIT]
            code = proc.wait()
            return code if code >= 0 else 128 - code, out
    except FileNotFoundError:
        print("Docker executable unavailable", file=sys.stderr)
        return 127, b"docker: command not found"
    except PermissionError:
        print("Docker executable could not be launched", file=sys.stderr)
        return 126, b""


def append_receipt(path, row):
    import json
    flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK
    descriptor = os.open(path, flags, 0o600)
    with os.fdopen(descriptor, "a", encoding="utf-8") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError("nonregular-receipt")
        stream.write(json.dumps(row, sort_keys=True) + "\n")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("operation", choices=sorted(OPERATIONS))
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    cmd = args.command[1:] if args.command[:1] == ["--"] else args.command
    if cmd[:2] != ["docker", "compose"]:
        raise SystemExit("Expected the isolated Docker Compose operation.")
    target = None
    try:
        if os.environ.get("GITHUB_ACTIONS") == "true":
            directory = Path(os.environ["RUNNER_TEMP"])
            if not directory.is_absolute() or not directory.is_dir():
                raise ValueError("invalid-runner-temporary-dir")
            target = directory / "base2-compose-stages.jsonl"
    except (KeyError, OSError, ValueError):
        print(WARN, file=sys.stderr)
    if target is None:
        # No CI opt-in or usable receipt directory: run the one original command.
        os.execvp(cmd[0], cmd)
    start = utc_now()
    code, sample = stream_command(cmd)
    end = utc_now()
    try:
        row = receipt(source_binding(), args.operation, 1, code, start, end, sample)
        print(row["commandId"], row["category"], row["exitCode"], flush=True)
        append_receipt(target, row)
    except (KeyError, OSError, ValueError, TypeError, subprocess.SubprocessError):
        print(WARN, file=sys.stderr)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
