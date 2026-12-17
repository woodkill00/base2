"""Validate the exact adjacent tool inventory before any privileged staging."""
from __future__ import annotations
import hashlib
from pathlib import Path
import re
import stat
import sys

EXPECTED = frozenset({
    ".github/release-tools/required-adjacent-suite-launcher",
    ".github/release-tools/required-adjacent-runner.py",
    ".github/release-tools/required_adjacent_suite_plan.py",
    ".github/release-tools/required-adjacent-chromium-launcher",
    ".github/release-tools/required-adjacent-chromium-guard.cjs",
    ".github/release-tools/required-adjacent-chromium-plan.cjs",
    ".github/release-tools/required-adjacent-other-launcher",
    ".github/release-tools/required-adjacent-other-guard.py",
    ".github/release-tools/required_other_engine_inventory.py",
    ".github/tools/run_evidence.py",
})
MANIFEST=".github/adjacent-release/protected-tools.sha256"
ENTRY=re.compile(r"([a-f0-9]{64})  ([a-zA-Z0-9_./-]{1,160})")

def read(root, name, size_limit):
    target=root / name
    for p in [target.parent, *target.parents]:
        if p == root:
            break
        if not p.is_dir() or p.is_symlink():
            raise ValueError("bundle-ancestor-invalid")
    initial = target.lstat()
    if not stat.S_ISREG(initial.st_mode) or not 0 < initial.st_size <= size_limit:
        raise ValueError("bundle-file-invalid")
    with target.open("rb") as stream:
        blob=stream.read(size_limit + 1)
    if len(blob)!=initial.st_size:
        raise ValueError("bundle-file-changed")
    return blob

def verify(root, expected_digest):
    manifest=read(root,MANIFEST,4096)
    if hashlib.sha256(manifest).hexdigest()!=expected_digest:
        raise ValueError("bundle-manifest-mismatch")
    entries={}
    for row in manifest.decode("ascii").splitlines():
        match=ENTRY.fullmatch(row)
        if not match:
            raise ValueError("bundle-entry-invalid")
        digest,name=match.groups()
        if name not in EXPECTED or name in entries:
            raise ValueError("bundle-entry-unexpected-or-duplicate")
        entries[name]=digest
    if entries.keys()!=EXPECTED:
        raise ValueError("bundle-entry-missing")
    for name,digest in entries.items():
        if hashlib.sha256(read(root,name,256*1024)).hexdigest()!=digest:
            raise ValueError("bundle-tool-mismatch")
    return len(entries)

if __name__=="__main__":
    if len(sys.argv)!=3 or not re.fullmatch(r"[a-f0-9]{64}",sys.argv[2]):
        raise SystemExit(2)
    try:
        count=verify(Path(sys.argv[1]).resolve(strict=True),sys.argv[2])
    except (OSError,ValueError,UnicodeError):
        print("Protected adjacent tool bundle refused.",file=sys.stderr)
        raise SystemExit(2)
    print(f"Protected adjacent tool bundle verified: {count} exact files.")
