"""Reject unlocked non-registry dependency sources before fetching Rust crates."""
from pathlib import Path
import re
import sys
import tomllib

with Path(sys.argv[1]).open("rb") as file:
    lock = tomllib.load(file)
packages = lock.get("package", [])
registry = [p for p in packages if "source" in p]
if not registry or any(
    p["source"] != "registry+https://github.com/rust-lang/crates.io-index"
    or not re.fullmatch("[0-9a-f]{64}", p.get("checksum", ""))
    for p in registry
):
    sys.exit("Missing checksums or unsupported dependency source in Cargo.lock")
print(f"Verified lock includes {len(registry)} checksum-pinned crates")
