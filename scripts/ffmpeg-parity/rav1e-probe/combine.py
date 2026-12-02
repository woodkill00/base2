"""Feasibility-only combined C ABI archive. Keep all inputs locked and private."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tomllib

root = Path("/work")
rav, svg = root / "rav1e-0.7.1", root / "librsvg-2.60.0"
work = root / "base2-media"
work.mkdir()
vendor = work / "vendor"
vendor.mkdir()


def phase(name, state):
    print("BASE2_RAV1E_PHASE", name, state, flush=True)


def entries(path):
    with path.open("rb") as f:
        entries = tomllib.load(f)["package"]
    assert entries and all(isinstance(p, dict) for p in entries)
    return entries


def registry_tuple(p):
    assert p["source"] == "registry+https://github.com/rust-lang/crates.io-index"
    assert re.fullmatch("[a-f0-9]{64}", p["checksum"])
    return p["name"], p["version"], p["checksum"]


sources = (rav, svg)
before = {p: (p / "Cargo.lock").read_bytes() for p in sources}
registry = {registry_tuple(p) for src in sources for p in entries(src / "Cargo.lock") if "source" in p}
local = {(p["name"], p["version"]) for src in sources for p in entries(src / "Cargo.lock") if "source" not in p}
local.add(("base2-media-rust", "0.1.0"))
expected = {(name, version): checksum for name, version, checksum in registry}
assert len(expected) == len(registry)
phase("vendor", "started")
for src in sources:
    dist = work / (src.name + "-vendor")
    subprocess.run(["cargo", "vendor", "--locked", "--offline", "--versioned-dirs", str(dist)], cwd=src, check=True)
    assert dist.is_dir()
    for path in sorted(dist.iterdir()):
        assert path.is_dir() and not path.is_symlink()
        pkg = tomllib.loads((path / "Cargo.toml").read_text())["package"]
        key = pkg["name"], pkg["version"]
        assert path.name == "-".join(key)
        checksum = json.loads((path / ".cargo-checksum.json").read_text())
        assert checksum["package"] == expected[key]
        target = vendor / path.name
        if target.exists():
            assert checksum == json.loads((target / ".cargo-checksum.json").read_text())
            shutil.rmtree(path)
        else:
            path.rename(target)
    dist.rmdir()
assert all((p / "Cargo.lock").read_bytes() == value for p, value in before.items())
phase("vendor", "complete")

(work / ".cargo").mkdir()
(work / ".cargo/config.toml").write_text(
    '[source.crates-io]\nreplace-with = "locked-supplier-union"\n'
    '[source.locked-supplier-union]\ndirectory = "vendor"\n'
    '[net]\noffline = true\n'
)
(work / "src").mkdir()
(work / "src/lib.rs").write_text("extern crate librsvg_c;\nextern crate rav1e;\n")
(work / "Cargo.toml").write_text(
    '[package]\nname = "base2-media-rust"\nversion = "0.1.0"\nedition = "2021"\n'
    '[lib]\ncrate-type = ["staticlib"]\n'
    '[dependencies]\n'
    'rav1e = { path = "../rav1e-0.7.1", features = ["capi"] }\n'
    'librsvg-c = { path = "../librsvg-2.60.0/librsvg-c", features = ["capi"] }\n'
    '[profile.release]\nlto = "thin"\ndebug = true\n'
)
env = dict(os.environ, RUSTFLAGS="-C target-feature=+crt-static", CARGO_NET_OFFLINE="true")
phase("resolution", "started")
subprocess.run(["cargo", "generate-lockfile", "--offline"], cwd=work, env=env, check=True)
lock = work / "Cargo.lock"
for package in entries(lock):
    if "source" in package:
        assert registry_tuple(package) in registry
    else:
        assert (package["name"], package["version"]) in local
phase("resolution", "complete")

phase("shared-rust", "started")
locked = lock.read_bytes()
subprocess.run(["cargo", "build", "--frozen", "--release", "-j4"], cwd=work, env=env, check=True)
assert lock.read_bytes() == locked
archive = work / "target/release/libbase2_media_rust.a"
assert archive.is_file() and 0 < archive.stat().st_size < 300_000_000
symbols = subprocess.check_output(["nm", "--extern-only", "--defined-only", str(archive)], stderr=subprocess.DEVNULL, text=True)
must_export = {"rav1e_version_short", "rav1e_context_new", "rsvg_handle_get_type", "rsvg_handle_render_document"}
assert must_export <= {l.split()[-1] for l in symbols.splitlines() if re.match(r"^[0-9a-fA-F]+ T ", l)}
phase("shared-rust", "complete")

phase("link-transfer", "started")
libdir = Path("/usr/local/lib")
shutil.copyfile(archive, libdir / archive.name)
for pkg, names in [
    ("rav1e", {"rav1e"}),
    ("librsvg-2.0", {"rsvg-2", "rsvg_2"}),
]:
    pcdir = Path(subprocess.check_output(["pkg-config", "--variable=pcfiledir", pkg], text=True).strip())
    assert pcdir == libdir / "pkgconfig"
    cfg = pcdir / (pkg + ".pc")
    content = cfg.read_text()
    lines = content.splitlines(keepends=True)
    idx, = [i for i, line in enumerate(lines) if line.startswith("Libs:")]
    match, = [name for name in names if re.search(r"(?:^|\s)-l" + re.escape(name) + r"(?=\s|$)", lines[idx])]
    lines[idx] = re.sub(r"(?<!\S)-l" + re.escape(match) + r"(?!\S)", "-lbase2_media_rust", lines[idx])
    cfg.write_text("".join(lines))
    old = libdir / ("lib" + match + ".a")
    assert old.is_file()
    old.unlink()
combined = subprocess.check_output(["pkg-config", "--static", "--libs", "rav1e", "librsvg-2.0"], text=True).split()
assert combined.count("-lbase2_media_rust") == 1
assert not {"-lrav1e", "-lrsvg-2", "-lrsvg_2"}.intersection(combined)
phase("link-transfer", "complete")
