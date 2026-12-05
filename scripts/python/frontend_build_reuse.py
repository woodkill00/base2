"""A same-run, fail-closed artifact fan-out for the existing Vite build."""

import argparse
import gzip
import hashlib
from html.parser import HTMLParser
import json
import os
from pathlib import Path, PurePosixPath
import platform
import re
import subprocess
import tarfile
from urllib.parse import urlsplit

from .release_process_evidence import identity, validate_build

MAX_FILES = 15000
MAX_BYTES = 512 * 1024 * 1024
COMMANDS = ("npm ci --legacy-peer-deps", "npm run build")
CHECKS = ("entrypoints", "inventory")


def digest(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


def build_identity():
    provenance = identity(
        git("rev-parse", "HEAD"), git("rev-parse", "HEAD^{tree}"),
        int(os.environ["GITHUB_RUN_ID"]), int(os.environ["GITHUB_RUN_ATTEMPT"]),
    )
    files = ["react-app/package.json", "react-app/package-lock.json", "react-app/vite.config.mjs"]
    inputs = {"commands": COMMANDS, "files": {p: digest(Path(p).read_bytes()) for p in files},
              "nodeOptions": os.environ.get("NODE_OPTIONS", "")}
    toolchain = {
        "node": subprocess.check_output(["node", "--version"], text=True).strip(),
        "npm": subprocess.check_output(["npm", "--version"], text=True).strip(),
        "runnerImage": os.environ.get("ImageOS", ""),
        "runnerImageVersion": os.environ.get("ImageVersion", ""),
        "python": platform.python_version(),
    }
    expected = {
        "source": provenance["source"], "tree": provenance["tree"],
        "inputs": digest(json.dumps(inputs, sort_keys=True).encode()),
        "toolchain": digest(json.dumps(toolchain, sort_keys=True).encode()),
        "platform": "linux-" + os.environ["RUNNER_ARCH"].lower(), "trust": "untrusted-pr",
    }
    return provenance, expected


def file_names(dist):
    if dist.is_symlink():
        raise ValueError("vite-output-not-directory")
    if not dist.exists():
        raise ValueError("vite-output-missing")
    if not dist.is_dir():
        raise ValueError("vite-output-not-directory")
    root = dist.resolve(strict=True)
    files = []
    size = 0
    for path in sorted(root.rglob("*")):
        if path.is_symlink() or not (path.is_dir() or path.is_file()):
            raise ValueError("dist-nonregular-member")
        if path.is_file():
            name = path.relative_to(root).as_posix()
            validate_name(name)
            size += path.stat().st_size
            files.append((name, path))
            if len(files) > MAX_FILES or size > MAX_BYTES:
                raise ValueError("dist-over-budget")
    if not files or not any(name == "index.html" for name, _ in files):
        raise ValueError("dist-index-missing")
    return files


def validate_name(name):
    if not isinstance(name, str) or len(name) > 512 or "\\" in name:
        raise ValueError("archive-member-path")
    relative = PurePosixPath(name)
    if (relative.is_absolute() or not relative.parts or relative.as_posix() != name
            or any(p in {"", ".", ".."} or p.startswith(".env") for p in relative.parts)):
        raise ValueError("archive-member-path")


def package(dist, out):
    binding, expected = build_identity()
    files = file_names(dist)
    out.mkdir(parents=True, exist_ok=True)
    artifact = out / "frontend.tar.gz"
    with artifact.open("wb") as output, gzip.GzipFile(fileobj=output, mode="wb", mtime=0) as gz:
        with tarfile.open(fileobj=gz, mode="w|") as archive:
            for name, path in files:
                info = tarfile.TarInfo(name)
                info.size = path.stat().st_size
                info.mode = 0o644
                with path.open("rb") as f:
                    archive.addfile(info, f)
    with artifact.open("rb") as f:
        artifact_digest = "sha256:" + hashlib.file_digest(f, "sha256").hexdigest()
    (out / "build.json").write_text(json.dumps({
        "binding": binding, "build": {**expected, "artifactDigest": artifact_digest},
    }, sort_keys=True) + "\n", encoding="utf-8")
    print(f"one verified build package; files={len(files)} bytes={artifact.stat().st_size}")


def inventory(archive, *, read_index=False):
    """Check regular members in place. No extraction or execution."""
    names = set()
    html = None
    total = 0
    with tarfile.open(archive, "r|gz") as tar:
        for item in tar:
            validate_name(item.name)
            if not item.isfile() or item.name in names or item.size < 0:
                raise ValueError("archive-invalid-member")
            names.add(item.name)
            total += item.size
            if len(names) > MAX_FILES or total > MAX_BYTES:
                raise ValueError("archive-over-budget")
            if item.name == "index.html" and read_index:
                if not 0 < item.size <= 256 * 1024:
                    raise ValueError("invalid-index-size")
                html = tar.extractfile(item).read(item.size).decode("utf-8")
    if "index.html" not in names or not any(n.startswith("assets/") for n in names):
        raise ValueError("archive-missing-runtime-assets")
    return names, html


class Entrypoints(HTMLParser):
    def __init__(self):
        super().__init__()
        self.refs = set()

    def handle_starttag(self, tag, attrs):
        obj = dict(attrs)
        if tag == "script" and obj.get("type") == "module":
            ref = obj.get("src")
        elif tag == "link" and obj.get("rel") in {"stylesheet", "modulepreload"}:
            ref = obj.get("href")
        else:
            return
        if ref:
            u = urlsplit(ref)
            if u.scheme or u.netloc or u.path.startswith("//"):
                raise ValueError("external-entrypoint")
            clean = u.path.removeprefix("./").removeprefix("/")
            validate_name(clean)
            self.refs.add(clean)


def consume(directory, check):
    binding, expected = build_identity()
    record = json.loads((directory / "build.json").read_text(encoding="utf-8"))
    if set(record) != {"binding", "build"} or record["binding"] != binding:
        raise ValueError("incorrect-producer-run")
    artifact = directory / "frontend.tar.gz"
    if not 0 < artifact.stat().st_size <= MAX_BYTES:
        raise ValueError("compressed-archive-over-budget")
    key = validate_build(expected, record["build"], artifact)
    names, html = inventory(artifact, read_index=check == "entrypoints")
    if check == "entrypoints":
        parser = Entrypoints()
        parser.feed(html)
        if not any(n.endswith(".js") for n in parser.refs) or not parser.refs <= names:
            raise ValueError("missing-compiled-entrypoint")
    print(f"{check} verified {len(names)} files from the same immutable build {key}")


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="mode", required=True)
    producer = sub.add_parser("package")
    producer.add_argument("dist", type=Path)
    producer.add_argument("directory", type=Path)
    consumer = sub.add_parser("consume")
    consumer.add_argument("directory", type=Path)
    consumer.add_argument("check", choices=CHECKS)
    args = parser.parse_args()
    try:
        if args.mode == "package":
            package(args.dist, args.directory)
        else:
            consume(args.directory, args.check)
    except (OSError, ValueError, KeyError, TypeError, tarfile.TarError, subprocess.CalledProcessError) as exc:
        detail = str(exc) if type(exc) is ValueError and re.fullmatch(r"[a-z][a-z0-9-]{0,63}", str(exc)) else "unclassified"
        print(f"frontend reuse failed: {detail}", flush=True)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
