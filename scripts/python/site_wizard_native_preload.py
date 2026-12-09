#!/usr/bin/env python3
"""Prepare six exact-image inputs on an explicitly authorized disposable Docker host."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

from scripts.python import site_wizard_native_acceptance as acceptance
from scripts.python import site_wizard_preview as preview
from scripts.python.site_wizard_runner import ROOT

HELPERS = {"edge": "nginx", "postgres": "postgres", "redis": "redis"}
BUILDERS = {
    "python_api": "python",
    "python_django": "python",
    "node": "node",
    "nginx": "nginx",
}
SOURCES = {"api": "api", "django": "django", "web": "react-app"}
FROM_LINES = {
    "api": {"FROM ${DOCKER_LIBRARY_REGISTRY}/python:${PYTHON_VERSION}": ("python_api", "")},
    "django": {"FROM ${DOCKER_LIBRARY_REGISTRY}/python:${PYTHON_VERSION}": ("python_django", "")},
    "web": {
        "FROM ${DOCKER_LIBRARY_REGISTRY}/node:${NODE_VERSION} AS build": ("node", " AS build"),
        "FROM ${DOCKER_LIBRARY_REGISTRY}/nginx:${NGINX_VERSION}": ("nginx", ""),
    },
}
HEX_ID = re.compile(r"sha256:[a-f0-9]{64}")
REV = re.compile(r"[a-f0-9]{40}")
STAGE_LIMIT_SECONDS = 600


class PreloadError(ValueError):
    """Stable, non-sensitive reason that prep could not finish."""


def _read_lock(lock: dict) -> dict[str, str]:
    if not isinstance(lock, dict) or set(lock) != {"schema_version", "platform", "images"}:
        raise PreloadError("invalid_pinned_image_lock")
    if lock["schema_version"] != 1 or lock["platform"] != "linux/amd64":
        raise PreloadError("unexpected_image_lock_platform")
    expectations = {**HELPERS, **BUILDERS}
    if not isinstance(lock["images"], dict) or set(lock["images"]) != set(expectations):
        raise PreloadError("invalid_pinned_image_lock")
    for role, repo in expectations.items():
        ref = lock["images"][role]
        if not isinstance(ref, str) or not re.fullmatch(repo + r"@sha256:[a-f0-9]{64}", ref):
            raise PreloadError("untrusted_image_reference")
    return lock["images"]


def _override_dockerfile(original: str, role: str, pins: dict[str, str]) -> str:
    expected = FROM_LINES[role].copy()
    output = []
    for line in original.splitlines():
        if re.match(r"^\s*FROM\s", line, re.I):
            if line not in expected:
                raise PreloadError("unexpected_checked_in_base_stage")
            key, suffix = expected.pop(line)
            line = "FROM " + pins[key] + suffix
        elif re.search(r"(?i)^\s*#\s*syntax=", line):
            raise PreloadError("unexpected_external_build_frontend")
        output.append(line)
    if expected:
        raise PreloadError("missing_checked_in_base_stage")
    return "\n".join(output) + "\n"


def _git(*args: str, output=None) -> str:
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    result = subprocess.run(["git", *args], cwd=ROOT, stdout=subprocess.PIPE if output is None else output,
                            stderr=subprocess.DEVNULL, check=True, timeout=30, env=env)
    return result.stdout.decode().strip() if output is None else ""


def _exact_commit() -> str:
    commit = _git("rev-parse", "HEAD")
    if (not REV.fullmatch(commit) or Path(_git("rev-parse", "--show-toplevel")).resolve() != ROOT
            or _git("status", "--porcelain", "--untracked-files=no")):
        raise PreloadError("exact_clean_checkout_required")
    return commit


def _image(engine: preview.LocalEngine, ref: str, *, dockerhub: bool) -> dict:
    info = acceptance._inspect(engine, ref)
    if dockerhub and not preview._matches_repo_digest(info, ref):
        raise PreloadError("pinned_repository_digest_not_available")
    if info.get("Os") != "linux" or info.get("Architecture") != "amd64":
        raise PreloadError("native_image_platform_mismatch")
    if not HEX_ID.fullmatch(info.get("Id") or ""):
        raise PreloadError("local_content_id_unavailable")
    return info


def _archive(commit: str, workspace: Path) -> None:
    archive = workspace / "source.tar"
    with archive.open("xb") as f:
        _git("archive", "--format=tar", commit, "--", *SOURCES.values(), output=f)
    with tarfile.open(archive, "r:") as f:
        f.extractall(workspace / "source", filter="data")
    archive.unlink()


def _verify_image_lock(engine: preview.LocalEngine, pins: dict[str, str]) -> dict[str, str]:
    image_ids = {}
    for ref in sorted(set(pins.values())):
        engine.run(["pull", "--platform", "linux/amd64", ref], timeout=180)
        image_ids[ref] = _image(engine, ref, dockerhub=True)["Id"]
    return image_ids


def _run(lock: dict, engine: preview.LocalEngine | None = None) -> dict:
    pins = _read_lock(lock)
    commit = _exact_commit()
    with tempfile.TemporaryDirectory(prefix="base2-wizard-preload-") as directory:
        workspace = Path(directory)
        empty = workspace / "docker-config"
        empty.mkdir(mode=0o700)
        runner = engine or preview.LocalEngine()
        runner.env = dict(runner.env)
        # Explicit no-secret Docker configuration. Base pulls are anonymous;
        # do not load workstation credentials or pass any build/pip/npm secrets.
        runner.env["DOCKER_CONFIG"] = str(empty)
        runner.env["HOME"] = str(workspace)
        inputs = _verify_image_lock(runner, pins)
        _archive(commit, workspace)
        result = {role: pins[role] for role in HELPERS}
        for role, source in SOURCES.items():
            context = workspace / "source" / source
            original = (context / "Dockerfile").read_text(encoding="utf8")
            transaction = workspace / f"{role}.Dockerfile"
            transaction.write_text(_override_dockerfile(original, role, pins), encoding="utf8")
            tag = f"base2-wizard-native-base-{role}:{commit}"
            labels = {
                "org.opencontainers.image.revision": commit,
                "dev.base2.preview.native-base.role": role,
                "dev.base2.preview.native-base.lock": hashlib.sha256(
                    json.dumps(inputs, sort_keys=True).encode()).hexdigest(),
            }
            if runner.run(["image", "ls", "--quiet", "--filter", f"reference={tag}"]):
                raise PreloadError("existing_native_base_tag")
            flattened = [item for key, value in labels.items() for item in ("--label", f"{key}={value}")]
            try:
                runner.run(["build", "--platform", "linux/amd64", "--pull=false", "--file", str(transaction),
                            "--tag", tag, *flattened, str(context)], timeout=STAGE_LIMIT_SECONDS)
            except preview.EngineError as exc:
                exc.diagnostic["stage"] = f"preload_{role}_base_image"
                raise
            info = _image(runner, tag, dockerhub=False)
            metadata = info["Config"].get("Labels") or {}
            if not all(metadata.get(key) == value for key, value in labels.items()):
                raise PreloadError("built_base_labels_mismatch")
            result[role] = {"ref": tag, "id": info["Id"]}
        acceptance.validate_bases(runner, result, commit)
        return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="store_true", help="explicitly pull/build on a disposable local Docker host")
    parser.add_argument("--lock", type=Path, default=ROOT / "scripts/config/site-wizard-native-images.json")
    args = parser.parse_args()
    try:
        if args.lock.stat().st_size > 4096:
            raise PreloadError("pinned_image_lock_too_large")
        lock = json.loads(args.lock.read_bytes())
        _read_lock(lock)
        if not args.run:
            print(json.dumps({"status": "plan_only", "native_resources_created": 0}, sort_keys=True))
            return 0
        print(json.dumps(_run(lock), sort_keys=True))
        return 0
    except preview.EngineError as exc:
        print(json.dumps({"status": "failed", "error_code": str(exc),
                          "docker": exc.diagnostic}, sort_keys=True), file=sys.stderr)
        return 2
    except (PreloadError, acceptance.AcceptanceError, preview.PreviewError) as exc:
        print(json.dumps({"status": "failed", "error_code": str(exc)}, sort_keys=True), file=sys.stderr)
        return 2
    except (OSError, ValueError, KeyError, subprocess.SubprocessError, tarfile.TarError):
        print(json.dumps({"status": "failed", "error_code": "native_preload_unavailable"}, sort_keys=True),
              file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
