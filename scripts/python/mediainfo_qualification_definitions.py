"""Prep-only full-CVD qualification inputs, never production FreshClam policy."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys

STOCK_SHA256 = "52b6d65a8f2379cde991fc6a3331e10f49c0906877997015aef1b19e6a144ca0"
QUALIFICATION_SHA256 = "4963dcbc7d93aecf824c2b748d29ef2c2ca145f9ba2d81cc941039e3625b8ea7"
STEMS = ("main", "daily", "bytecode")
LIMIT = 4096


class PreparationError(ValueError):
    pass


def check(condition, code):
    if not condition:
        raise PreparationError(code)


def read_regular(path, limit=LIMIT):
    # Read only an exact bounded, non-symlink regular source.
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as source:
        check(stat.S_ISREG(os.fstat(source.fileno()).st_mode), "qualification-input-not-regular")
        data = source.read(limit + 1)
    check(0 < len(data) <= limit, "qualification-input-size")
    return data


def write_new(path, data, mode=0o600):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
    with os.fdopen(fd, "wb") as out:
        out.write(data)
        out.flush()
        os.fchmod(out.fileno(), mode)


def make_config(stock, config, receipt):
    before = read_regular(stock)
    check(hashlib.sha256(before).hexdigest() == STOCK_SHA256, "qualification-stock-config-digest")
    old, new = b"ScriptedUpdates yes\n", b"ScriptedUpdates no\n"
    check(before.count(old) == 1 and new not in before, "qualification-stock-config-directive")
    after = before.replace(old, new, 1)
    check(hashlib.sha256(after).hexdigest() == QUALIFICATION_SHA256, "qualification-config-digest")
    # The pinned updater runs as UID:GID 100:101. Its scratch mount is read-only;
    # the directory remains private to the runner, the mounted file readable.
    write_new(config, after, 0o444)
    check(hashlib.sha256(read_regular(config)).hexdigest() == QUALIFICATION_SHA256,
          "qualification-config-readback")
    safe = {"schemaVersion": 1, "proofKind": "configuration_only",
            "stockSha256": STOCK_SHA256, "qualificationSha256": QUALIFICATION_SHA256,
            "scriptedUpdates": False}
    write_new(receipt, (json.dumps(safe, sort_keys=True) + "\n").encode("ascii"))


def split_snapshot(snapshot, files, sidecars):
    raw = read_regular(snapshot)
    try:
        lines = raw.decode("ascii").splitlines(keepends=True)
    except UnicodeDecodeError as exc:
        raise PreparationError("qualification-snapshot-encoding") from exc
    check(len(lines) == 6, "qualification-snapshot-inventory")
    for stem, cvd, side in zip(STEMS, lines[:3], lines[3:]):
        check(re.fullmatch(r"[a-f0-9]{64}  " + stem + r"\.cvd\n", cvd),
              "qualification-cvd-row")
        check(re.fullmatch(r"[a-f0-9]{64}  " + stem + r"-[0-9]{1,12}\.cvd\.sign\n", side),
              "qualification-sidecar-row")
    # Both projections are validated before writing; the existing HTTP proof
    # still receives exactly the three primary signed-file digests.
    write_new(files, "".join(lines[:3]).encode("ascii"))
    write_new(sidecars, "".join(lines[3:]).encode("ascii"))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("config", "split"))
    parser.add_argument("first", type=Path)
    parser.add_argument("second", type=Path)
    parser.add_argument("third", type=Path)
    args = parser.parse_args()
    try:
        func = make_config if args.mode == "config" else split_snapshot
        func(args.first, args.second, args.third)
    except (PreparationError, OSError, TypeError, ValueError) as exc:
        reason = str(exc) if isinstance(exc, PreparationError) else "qualification-local-io"
        print(f"::error::MediaInfo definition qualification rejected ({reason})", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
