#!/usr/bin/env python3
"""Local-only, same-run FFmpeg bundle shadow; not a release or security verdict."""
import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import tempfile
from pathlib import Path

BIN = {"ffmpeg", "ffprobe", "versions.json", "ffmpeg-static-xml.json", "linked-origins.json",
       "ffmpeg.link.json", "ffprobe.link.json"}
LIMIT = 256 * 1024 * 1024
LOCKS = {"Dockerfile.candidate", "signed-sources.sha256", "build-context.sha256", "toolchain.json",
         "apk-indexes.json"}
RECIPE = "fa08c9a286b772caf422aeccecf4eb391fe7b1c9ebc9e076c5837219bc633563"


def fail(message):
    raise ValueError(message)


def regular(path, limit=LIMIT):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(path, flags), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode):
            fail("input is not a regular file")
        size = info.st_size
        if not 0 < size <= limit:
            fail("input has invalid size")
        return hashlib.file_digest(stream, "sha256").hexdigest()


def packed(obj):
    return (json.dumps(obj, sort_keys=True, separators=(",", ":")) + "\n").encode()


def read(path):
    regular(path, 1024 * 1024)
    return json.loads(path.read_bytes())


def manifest(prepared):
    if regular(prepared / "Dockerfile.candidate") != RECIPE:
        fail("unexpected production recipe")
    values = {p: regular(prepared / p, 2 * 1024 * 1024) for p in sorted(LOCKS)}
    versions = read(prepared / "toolchain.json")
    if set(versions) != {"docker", "buildx", "builder", "buildScriptTree", "arch", "run", "attempt", "boot"}:
        fail("incomplete toolchain binding")
    if versions["arch"] != "x86_64" or not re.fullmatch("[0-9a-f]{40}", versions["buildScriptTree"]):
        fail("unsupported architecture or unbound tree")
    for label, pattern in (("boot", "[0-9a-f-]{36}"), ("run", "[1-9][0-9]{0,19}"),
                           ("attempt", "[1-9][0-9]{0,3}")):
        if not re.fullmatch(pattern, versions[label]):
            fail("invalid runner identity")
    if any(not isinstance(versions[k], str) or not versions[k].strip() or len(versions[k]) > 8192
           for k in ("docker", "buildx", "builder")):
        fail("missing toolchain identity")
    indexes = read(prepared / "apk-indexes.json")
    if set(indexes) != {"main", "community"} or any(
        not re.fullmatch("[0-9a-f]{64}", v) for v in indexes.values()
    ):
        fail("missing verified Alpine index identity")
    return {"schema": 1, "profile": "ffmpeg-9.1-fontconfig-link-verified-amd64",
            "scope": "same-private-runner-attempt-only", "inputs": values}


def require_private(path):
    s = path.lstat()
    if not stat.S_ISDIR(s.st_mode) or s.st_uid != os.getuid() or s.st_mode & 0o077:
        fail("cache root is not private")
    if path != path.resolve():
        fail("cache root must be canonical")


def bins(root):
    if {f.name for f in root.iterdir()} != BIN:
        fail("unexpected FFmpeg export members")
    return {name: regular(root / name) for name in sorted(BIN)}


def verify_parity(path, files):
    verdict = read(path)
    expected = {"recipeSha256": RECIPE, "builderVersionsSha256": files["versions.json"],
                "staticXmlReceiptSha256": files["ffmpeg-static-xml.json"],
                "linkedOriginsSha256": files["linked-origins.json"],
                "linkReceiptsSha256": {name: files[name + ".link.json"] for name in ("ffmpeg", "ffprobe")},
                "loopbackHTTPS": "ca_verified", "loopbackSRT": "aes128_20_frames"}
    if any(verdict.get(k) != v for k, v in expected.items()):
        fail("runtime parity receipt is incomplete or its bytes differ")
    if any(verdict.get("binaries", {}).get(name, {}).get("sha256") != files[name]
           for name in ("ffmpeg", "ffprobe")):
        fail("runtime parity does not bind both binaries")


def record(cache, prep, final_prep, source, parity_file):
    require_private(cache)
    binding = manifest(prep)
    if binding != manifest(final_prep):
        fail("build inputs changed between preparation and verified runtime")
    key = hashlib.sha256(packed(binding)).hexdigest()
    files = bins(source)
    verify_parity(parity_file, files)
    with tempfile.TemporaryDirectory(dir=cache, prefix=".new-") as d:
        target = Path(d) / "entry"
        target.mkdir(0o700)
        dest = target / "export"
        dest.mkdir(0o700)
        for name in sorted(BIN):
            shutil.copyfile(source / name, dest / name)
        if bins(dest) != files:
            fail("export changed while storing")
        (target / "receipt.json").write_bytes(packed({"binding": binding, "files": files}))
        target.rename(cache / key)
    return key


def restore(cache, prep, output):
    require_private(cache)
    binding = manifest(prep)
    key = hashlib.sha256(packed(binding)).hexdigest()
    source = cache / key
    if not source.exists() and not source.is_symlink():
        return None
    require_private(source)
    require_private(source / "export")
    if {f.name for f in source.iterdir()} != {"export", "receipt.json"}:
        fail("unexpected stored members")
    receipt = read(source / "receipt.json")
    files = bins(source / "export")
    if receipt != {"binding": binding, "files": files}:
        fail("stored provenance or bytes changed")
    with tempfile.TemporaryDirectory(dir=output.parent, prefix=".ffmpeg-verified-") as d:
        dest = Path(d) / "export"
        dest.mkdir(0o700)
        for name in sorted(BIN):
            f = dest / name
            shutil.copyfile(source / "export" / name, f)
            f.chmod(0o700 if name in {"ffmpeg", "ffprobe"} else 0o600)
        if bins(dest) != files:
            fail("export changed while restoring")
        if output.exists() or output.is_symlink():
            fail("output already exists")
        dest.rename(output)
    return key


def main():
    p = argparse.ArgumentParser(description=__doc__)
    group = p.add_subparsers(required=True, dest="command")
    put = group.add_parser("record")
    get = group.add_parser("restore")
    for cmd in (put, get):
        cmd.add_argument("cache", type=Path)
        cmd.add_argument("prepared", type=Path)
    put.add_argument("prepared_after", type=Path)
    put.add_argument("verified_export", type=Path)
    put.add_argument("parity_receipt", type=Path)
    get.add_argument("output", type=Path)
    a = p.parse_args()
    try:
        if a.command == "record":
            key = record(a.cache, a.prepared, a.prepared_after, a.verified_export, a.parity_receipt)
            print(packed({"state": "recorded", "key": key}).decode(), end="")
        else:
            key = restore(a.cache, a.prepared, a.output)
            print(packed({"state": "hit" if key else "miss", "key": key}).decode(), end="")
            return 0 if key else 3
    except (OSError, TypeError, AttributeError, ValueError):
        print('{"state":"rejected"}')
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
