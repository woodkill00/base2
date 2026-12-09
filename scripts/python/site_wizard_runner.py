#!/usr/bin/env python3
"""Local operator-only generation boundary; never launches a preview or provider."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import uuid
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.python.create_base2_site import ID, ROOT, SECRET, FactoryError, generate
from scripts.python.module_registry import ModuleContractError
from scripts.python.site_manifest import ManifestError
from scripts.python.site_wizard_profile import WizardProfileError, materialize_runtime_profile

FIELDS = {"attempt_id", "profile_id", "name", "description", "theme", "modules"}
THEMES = frozenset({"obsidian", "volcanic"})
MODULES = frozenset({"gallery", "forms"})
COMMIT = re.compile(r"[0-9a-f]{40}")
MAX_JOB_BYTES = 4096
STARTER = "factory_profiles/blog-portfolio.json"


class WizardError(ValueError):
    """A bounded machine-readable failure, with no content in the message."""


def _json_bytes(value: dict[str, Any]) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def _validated_job(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict) or set(payload) != FIELDS:
        raise WizardError("invalid_request")
    attempt = payload["attempt_id"]
    try:
        valid_uuid = isinstance(attempt, str) and str(uuid.UUID(attempt)) == attempt
    except ValueError:
        valid_uuid = False
    profile = payload["profile_id"]
    if not valid_uuid or not isinstance(profile, str) or not ID.fullmatch(profile):
        raise WizardError("invalid_identity")
    for field, low, high in (("name", 3, 120), ("description", 10, 500)):
        value = payload[field]
        if (not isinstance(value, str) or not low <= len(value) <= high
                or value != value.strip() or not value.isprintable() or SECRET.search(value)
                or any(sequence in value for sequence in ("$$", "$&", "$`", "$'"))):
            raise WizardError("invalid_brand")
    if not isinstance(payload["theme"], str) or payload["theme"] not in THEMES:
        raise WizardError("unsupported_theme")
    chosen = payload["modules"]
    if (not isinstance(chosen, list) or len(chosen) > len(MODULES)
            or any(not isinstance(item, str) or item not in MODULES for item in chosen)
            or len(set(chosen)) != len(chosen)):
        raise WizardError("unsupported_module_selection")
    return {**payload, "modules": sorted(chosen)}


def _starter(source_commit: str) -> dict[str, Any]:
    try:
        result = subprocess.run(
            ["git", "show", f"{source_commit}:{STARTER}"],
            cwd=ROOT, check=True, capture_output=True, timeout=10,
        )
        value = json.loads(result.stdout)
        if (not isinstance(value, dict) or value.get("id") != "blog-portfolio"
                or not isinstance(value.get("modules"), list)
                or not {"portfolio", "gallery", "forms"} <= set(value["modules"])):
            raise WizardError("starter_unavailable")
        return value
    except (OSError, ValueError, TypeError, subprocess.SubprocessError) as exc:
        raise WizardError("starter_unavailable") from exc


def _private_directory(path: Path) -> None:
    if not path.is_absolute() or path.resolve() != path or not path.is_dir():
        raise WizardError("unsafe_state_directory")
    if os.name == "posix" and (path.stat().st_uid != os.getuid() or path.stat().st_mode & 0o077):
        raise WizardError("unsafe_state_permissions")


def _write_new(path: Path, obj: dict[str, Any]) -> None:
    with path.open("xb") as stream:
        stream.write(_json_bytes(obj) + b"\n")


def _write_receipt(attempt_root: Path, receipt: dict[str, Any]) -> None:
    temporary = attempt_root / "receipt.tmp"
    _write_new(temporary, receipt)
    os.replace(temporary, attempt_root / "receipt.json")


def _private_pilot_json(path: Path) -> Any:
    # The opt-in pilot is Linux-only. Read bounded regular files from the
    # already validated owner directory without following aliases or FIFOs.
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                or info.st_uid != os.getuid() or info.st_size > MAX_JOB_BYTES):
            raise WizardError("invalid_receipt")
        value = stream.read(MAX_JOB_BYTES + 1)
    if len(value) > MAX_JOB_BYTES:
        raise WizardError("invalid_receipt")
    return json.loads(value, object_pairs_hook=_object)


def _existing_receipt(attempt_root: Path, reservation: dict[str, Any], child_id: str, *,
                      strict_pilot: bool = False) -> dict[str, Any]:
    _private_directory(attempt_root)
    try:
        def read(name: str) -> Any:
            path = attempt_root / name
            return _private_pilot_json(path) if strict_pilot else json.loads(path.read_bytes())

        if read("reservation.json") != reservation:
            raise WizardError("attempt_conflict")
        value = read("receipt.json")
    except (OSError, json.JSONDecodeError) as exc:
        raise WizardError("attempt_in_progress_or_interrupted") from exc
    if (not isinstance(value, dict) or set(value) != {
            "schema_version", "attempt_id", "child_id", "status", "stage", "source_commit",
            "source_tree", "error_code",
        } or value["schema_version"] != 1 or value["attempt_id"] != reservation["attempt_id"]
            or value["source_commit"] != reservation["source_commit"]
            or value["child_id"] != child_id or value["status"] not in ("generated", "failed")):
        raise WizardError("invalid_receipt")
    if value["status"] == "generated":
        if (value["stage"] != "complete" or value["error_code"] is not None
                or not isinstance(value["source_tree"], str) or not COMMIT.fullmatch(value["source_tree"])
                or not (attempt_root / "site").is_dir() or (attempt_root / "site").is_symlink()):
            raise WizardError("generated_artifact_unavailable")
    elif (value["stage"] != "archive" or value["source_tree"] is not None
          or value["error_code"] not in (
              "generation_failed", "incompatible_modules", "attempt_cleanup_failed", "child_identity_reserved",
              "runtime_profile_failed",
          )):
        raise WizardError("invalid_receipt")
    return value


def verified_generation(payload: Any, *, source_commit: str, state_root: Path) -> dict[str, Any]:
    """Read an already produced receipt without retrying or regenerating anything."""
    job = _validated_job(payload)
    if not isinstance(source_commit, str) or not COMMIT.fullmatch(source_commit):
        raise WizardError("invalid_source_commit")
    _private_directory(state_root)
    reservation = {
        "schema_version": 1,
        "attempt_id": job["attempt_id"],
        "source_commit": source_commit,
        "request_digest": hashlib.sha256(_json_bytes(job)).hexdigest(),
    }
    return _existing_receipt(state_root / job["attempt_id"], reservation,
                             f"base2-child-{job['profile_id']}", strict_pilot=True)


def execute_generation(payload: Any, *, source_commit: str, state_root: Path) -> dict[str, Any]:
    """Export under an exclusively reserved local directory; return only a redacted receipt.

    A DB-backed caller must reserve profile IDs uniquely, and revalidate authority before
    acknowledging output. The host must own and exclusively configure its state directory.
    An incomplete attempt is never automatically reclaimed; a fresh attempt can be queued.
    """
    job = _validated_job(payload)
    if not isinstance(source_commit, str) or not COMMIT.fullmatch(source_commit):
        raise WizardError("invalid_source_commit")
    _private_directory(state_root)
    starter = _starter(source_commit)
    child_id = f"base2-child-{job['profile_id']}"
    attempt_root = state_root / job["attempt_id"]
    reservation = {
        "schema_version": 1,
        "attempt_id": job["attempt_id"],
        "source_commit": source_commit,
        "request_digest": hashlib.sha256(_json_bytes(job)).hexdigest(),
    }
    try:
        attempt_root.mkdir(mode=0o700)
    except FileExistsError:
        return _existing_receipt(attempt_root, reservation, child_id)
    except OSError as exc:
        raise WizardError("attempt_reservation_failed") from exc

    receipt = {
        "schema_version": 1, "attempt_id": job["attempt_id"],
        "child_id": child_id,
        "status": "failed", "stage": "archive", "source_commit": source_commit,
        "source_tree": None, "error_code": "generation_failed",
    }
    profile = attempt_root / "profile.json"
    output = attempt_root / "site"
    try:
        _write_new(attempt_root / "reservation.json", reservation)
        try:
            _write_new(state_root / f"{child_id}.json", {
                "schema_version": 1, "attempt_id": job["attempt_id"],
            })
        except FileExistsError:
            receipt["error_code"] = "child_identity_reserved"
            _write_receipt(attempt_root, receipt)
            return receipt
        _write_new(profile, {
            **starter,
            "id": job["profile_id"], "name": job["name"], "description": job["description"],
            "modules": [item for item in starter["modules"] if item not in MODULES] + job["modules"],
            "secretRefs": [],
        })
        provenance = generate(profile_path=profile, output=output, commit=source_commit)
        receipt["error_code"] = "runtime_profile_failed"
        materialize_runtime_profile(output, job=job, provenance=provenance)
        receipt.update(status="generated", stage="complete", source_tree=provenance["baseTree"],
                       error_code=None)
    except (
        OSError, FactoryError, ModuleContractError, ManifestError, WizardProfileError,
        json.JSONDecodeError, subprocess.SubprocessError,
    ) as exc:
        if isinstance(exc, ModuleContractError):
            receipt["error_code"] = "incompatible_modules"
        # 'site' lives beneath the freshly reserved, private project directory.
        if output.is_dir():
            try:
                shutil.rmtree(output)
            except OSError:
                receipt["error_code"] = "attempt_cleanup_failed"
    finally:
        profile.unlink(missing_ok=True)
    try:
        _write_receipt(attempt_root, receipt)
    except OSError as exc:
        raise WizardError("receipt_write_failed") from exc
    return receipt


def _object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for k, item in pairs:
        if k in value:
            raise WizardError("invalid_request")
        value[k] = item
    return value


def main() -> int:
    """Read a single bounded JSON job on stdin; paths come from local worker config."""
    try:
        raw = sys.stdin.buffer.read(MAX_JOB_BYTES + 1)
        if len(raw) > MAX_JOB_BYTES:
            raise WizardError("request_too_large")
        root = os.environ.get("BASE2_WIZARD_STATE_ROOT")
        commit = os.environ.get("BASE2_WIZARD_SOURCE_COMMIT")
        if not root or not commit:
            raise WizardError("local_runner_not_configured")
        payload = json.loads(raw, object_pairs_hook=_object)
        result = execute_generation(payload, source_commit=commit, state_root=Path(root))
    except (UnicodeError, json.JSONDecodeError, RecursionError):
        print(json.dumps({"error_code": "invalid_request"}))
        return 2
    except WizardError as exc:
        print(json.dumps({"error_code": str(exc)}))
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0 if result["status"] == "generated" else 1


if __name__ == "__main__":
    raise SystemExit(main())
