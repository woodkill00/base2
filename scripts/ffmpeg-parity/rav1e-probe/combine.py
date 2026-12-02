"""Feasibility-only combined C ABI archive. Keep all inputs locked and private."""
import hashlib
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
lock = work / "Cargo.lock"
pin = root / "Cargo.lock.combined"
assert hashlib.sha256(pin.read_bytes()).hexdigest() == "ca80323adf9ffd9e673c9ee38db66340c0d4a3c87b38d259a8b9e0a9912a5aaf"
shutil.copyfile(pin, lock)
for package in entries(lock):
    if "source" in package:
        assert registry_tuple(package) in registry
    else:
        assert (package["name"], package["version"]) in local
locked = lock.read_bytes()
assert len(locked) < 200_000
rows = []
for pkg in entries(lock):
    assert set(pkg) <= {"name", "version", "source", "checksum", "dependencies"}
    assert re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,98}", pkg["name"])
    assert re.fullmatch(r"\d+\.\d+\.\d+(?:[+.-][A-Za-z0-9.+-]+)?", pkg["version"])
    for dep in pkg.get("dependencies", []):
        assert re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*(?: \d+\.\d+\.\d+(?:[+.-][A-Za-z0-9.+-]+)?)?", dep)
    rows.append({key: pkg[key] for key in ("name", "version", "checksum") if key in pkg})
assert re.fullmatch(rb'(?s)(?:[ -~]+\n|\n)+', locked) and b"file://" not in locked
out = root / "export"
(out / "cargo-lock.json").write_text(json.dumps({"sha256": hashlib.sha256(locked).hexdigest(), "packages": rows}, sort_keys=True) + "\n")
(out / "Cargo.lock").write_bytes(locked)
phase("resolution", "complete")

phase("target", "started")
rust_version = subprocess.check_output(["rustc", "-vV"], cwd=work, text=True, timeout=20)
targets = re.findall(r"^host: (x86_64-(?:alpine|unknown)-linux-musl)$", rust_version, re.M)
if len(targets) != 1:
    raise SystemExit("Expected a single native Alpine x86_64 Rust target")
target = targets[0]
phase("target", "complete")
phase("shared-rust", "started")
jlog, elog = work / "compiler.private.jsonl", work / "compiler.private.stderr"
with jlog.open("w") as jo, elog.open("w") as eo:
    result = subprocess.run(
        ["cargo", "build", "--frozen", "--release", "--target", target, "-j4", "--message-format=json"],
        cwd=work, env=env, stdout=jo, stderr=eo,
    )
if result.returncode:
    def category(message):
        s = message.casefold()
        if "cannot produce proc-macro" in s or "does not support these crate types" in s:
            return "host_proc_macro_target"
        if any(w in s for w in ("could not find system library", "pkg-config", "system library")):
            return "native_dependency"
        if any(w in s for w in ("linking with", "undefined reference", "multiple definition", "could not exec the linker")):
            return "linker"
        if any(w in s for w in ("custom build command", "proc macro panicked", "build script")):
            return "build_script"
        if "unresolved import" in s or "unresolved module" in s:
            return "rust_import"
        if "no method named" in s or "mismatched types" in s:
            return "rust_api"
        if "no space left" in s or "signal: 9" in s or "out of memory" in s:
            return "resource"
        return "unclassified_compiler"
    safe = set()
    public_crates = {name.replace("-", "_") for name, _ in expected} | {
        name.replace("-", "_") for name, _ in local
    }
    with jlog.open() as jo:
        for row in jo:
            try:
                record = json.loads(row)
            except ValueError:
                continue
            if not isinstance(record, dict) or record.get("reason") != "compiler-message":
                continue
            msg = record.get("message") or {}
            if msg.get("level") != "error":
                continue
            raw = " ".join(str(part.get("message", "")) for part in [msg, *msg.get("children", [])])
            code = (msg.get("code") or {}).get("code", "")
            crate = (record.get("target") or {}).get("name", "").replace("-", "_")
            safe.add((crate if crate in public_crates else "other",
                      code if re.fullmatch(r"E\d{4}", code) else "none", category(raw)))
    if not safe:
        safe.add(("other", "none", category(elog.read_text(errors="replace")[-65_536:])))
    for crate, code, kind in sorted(safe)[:20]:
        print("BASE2_RAV1E_BUILD_DIAGNOSTIC", crate, code, kind, flush=True)
    raise SystemExit(result.returncode)
assert lock.read_bytes() == locked
phase("shared-rust", "complete")

phase("archive", "started")
archive = work / "target" / target / "release/libbase2_media_rust.a"
assert archive.is_file() and 0 < archive.stat().st_size < 960_000_000
phase("archive", "complete")

phase("abi", "started")
symbols = subprocess.check_output(["nm", "--extern-only", "--defined-only", str(archive)], stderr=subprocess.DEVNULL, text=True)
must_export = {"rav1e_version_short", "rav1e_context_new", "rsvg_handle_get_type", "rsvg_handle_render_document"}
assert must_export <= {l.split()[-1] for l in symbols.splitlines() if re.match(r"^[0-9a-fA-F]+ T ", l)}
phase("abi", "complete")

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
