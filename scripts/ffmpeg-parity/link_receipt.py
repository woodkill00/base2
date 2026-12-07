"""Record what the linker retained, not every dependency installed to build."""
from collections import defaultdict
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess

ALLOCATED = re.compile(
    r'^\s+(?:\.[^\s]+\s+)?(0x[\da-fA-F]+)\s+(0x[\da-fA-F]+)\s+'
    r'([^\s()]+\.a)\(([^\s()]+)\)(?:\s|$)'
)
BEGIN = "Linker script and memory map"
SKIP = re.compile(r'^(?:\.debug|\.zdebug|\.comment|\.note\.GNU-stack|\.gnu\.attributes)')


def digest(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def linked_members(text: str) -> dict[str, set[str]]:
    head, marker, body = text.partition(BEGIN)
    if not marker or BEGIN in body:
        raise ValueError("Expected one GNU ld live memory map")
    archives = defaultdict(set)
    output_section = None
    for line in body.splitlines():
        if line.startswith("."):
            output_section = line.split(maxsplit=1)[0]
            continue
        if output_section is None or SKIP.match(output_section):
            continue
        found = ALLOCATED.match(line)
        if found and int(found[1], 16) and int(found[2], 16):
            archives[found[3]].add(found[4])
    if not archives:
        raise ValueError("The link map contains no allocated archive members")
    return dict(archives)


def package_owner(path: Path) -> str | None:
    completed = subprocess.run(
        ["apk", "info", "--who-owns", str(path)], capture_output=True,
        timeout=5, text=True, check=False,
    )
    if completed.returncode == 1:
        return None
    completed.check_returncode()
    _, marker, owner = completed.stdout.rstrip("\n").rpartition(" is owned by ")
    if not marker or not re.fullmatch(r"[A-Za-z0-9_.+-]+", owner):
        raise ValueError("Unexpected package ownership receipt")
    return owner


def build_receipt(link_map: Path, binary: Path, link_root: Path, *, apk: bool) -> dict:
    if link_map.stat().st_size > 128 * 1024 * 1024:
        raise ValueError("Unexpectedly large link map")
    archives = {}
    for path, object_names in linked_members(link_map.read_text()).items():
        archive = Path(path)
        if not archive.is_absolute():
            archive = link_root / archive
        archive = archive.resolve(strict=True)
        if not archive.is_file():
            raise ValueError("Link map archive is not a regular file")
        h = digest(archive)
        key = (archive.name, h)
        row = archives.setdefault(key, {"members": set(), "owner": package_owner(archive) if apk else None})
        row["members"].update(object_names)
    return {
        "schemaVersion": 1,
        "binarySha256": digest(binary),
        "linkMapSha256": digest(link_map),
        "archives": [
            {"name": name, "sha256": sha, "members": len(row["members"]), "apkOwner": row["owner"]}
            for (name, sha), row in sorted(archives.items())
        ],
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--map", required=True, type=Path)
    parser.add_argument("--binary", required=True, type=Path)
    parser.add_argument("--link-root", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--apk", action="store_true")
    args = parser.parse_args()
    receipt = build_receipt(args.map, args.binary, args.link_root, apk=args.apk)
    with args.output.open("x") as target:
        target.write(json.dumps(receipt, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
