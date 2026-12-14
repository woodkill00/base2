"""Best-effort per-run metadata, separate from authoritative lease state."""

import hashlib
import json
import os
import stat
import sys
from contextlib import suppress
from datetime import UTC, datetime

_STAGES = {
    "schedule",
    "create",
    "readiness",
    "bootstrap",
    "health",
    "dns",
    "probe",
    "launch",
    "rollback",
    "teardown",
}
_RESULTS = {
    "started",
    "failed",
    "completed",
    "requested",
    "reconciliation-required",
    "not-due",
    "destroyed",
    "interrupted",
}


def run_key(run_id):
    return hashlib.sha256(run_id.encode()).hexdigest()[:16]


def record(root, run_id, stage, outcome, error=None):
    """A diagnostic failure cannot authorize an action or suppress an exception."""
    try:
        if stage not in _STAGES or outcome not in _RESULTS:
            raise ValueError
        data = dict(
            run=run_key(run_id), stage=stage, outcome=outcome, utc=datetime.now(UTC).isoformat()
        )
        if error is not None:
            data["category"] = next(
                (
                    label
                    for cls, label in (
                        (TimeoutError, "timeout"),
                        (PermissionError, "denied"),
                        (OSError, "io"),
                        (ValueError, "invalid"),
                        (KeyboardInterrupt, "interrupted"),
                    )
                    if isinstance(error, cls)
                ),
                "unclassified",
            )
        directory = root / "diagnostics"
        directory.mkdir(mode=0o700, exist_ok=True)
        dfd = os.open(directory, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
        try:
            st = os.fstat(dfd)
            if st.st_uid != os.geteuid() or st.st_mode & 0o077:
                raise PermissionError
            flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK
            fd = os.open(data["run"] + ".jsonl", flags, 0o600, dir_fd=dfd)
            try:
                st = os.fstat(fd)
                if (
                    not stat.S_ISREG(st.st_mode)
                    or st.st_nlink != 1
                    or st.st_mode & 0o077
                    or st.st_uid != os.geteuid()
                ):
                    raise PermissionError
                if st.st_size >= 1024 * 1024:
                    raise OverflowError
                row = (json.dumps(data, sort_keys=True) + "\n").encode()
                if os.write(fd, row) != len(row):
                    raise OSError
            finally:
                os.close(fd)
        finally:
            os.close(dfd)
    except Exception as exc:
        with suppress(Exception):
            flag = "truncated" if isinstance(exc, OverflowError) else "unavailable"
            print("preview-event-evidence:" + flag, file=sys.stderr)
