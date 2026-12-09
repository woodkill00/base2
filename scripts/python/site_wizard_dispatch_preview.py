"""Opt-in bridge for a trusted operator's disposable local preview, never an API."""

from __future__ import annotations

import json
import os
import re
import stat
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from scripts.python import site_wizard_native_acceptance as native
from scripts.python import site_wizard_preview as preview
from scripts.python.site_wizard_runner import ROOT, verified_generation
from scripts.python.validate_generated_site import validate

CHECK_SECONDS = 5
LOOPBACK = re.compile(r"https://127\.0\.0\.1:([1-9][0-9]{0,4})/")


@dataclass(frozen=True)
class Pilot:
    node_modules: Path
    bases: dict

    @classmethod
    def read(cls, node_modules: Path, image_file: Path) -> Pilot:
        with os.fdopen(os.open(image_file, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > 4096:
                raise preview.PreviewError("invalid_operator_preview_config")
            raw = stream.read(4097)
        if len(raw) > 4096:
            raise preview.PreviewError("invalid_operator_preview_config")
        bases = json.loads(raw)
        if not isinstance(bases, dict) or set(bases) != preview.IMAGE_ROLES:
            raise preview.PreviewError("invalid_operator_preview_config")
        return cls(node_modules.resolve(strict=True), bases)


def verify_checkout(commit: str) -> None:
    if (
        native._checked(["git", "rev-parse", "HEAD"], stage="exact_source_unavailable", cwd=ROOT)
        .decode().strip() != commit
        or native._checked(["git", "status", "--porcelain", "--untracked-files=no"],
                           stage="exact_source_unavailable", cwd=ROOT).strip()
    ):
        raise preview.PreviewError("exact_clean_checkout_required")


def _remove_images(engine: preview.LocalEngine, tags: list[str], cfg: dict, commit: str) -> None:
    for tag in reversed(tags):
        info = native._inspect(engine, tag)
        labels = info["Config"].get("Labels") or {}
        if (
            labels.get("dev.base2.preview.acceptance") != cfg["attempt_id"]
            or labels.get("dev.base2.preview.profile") != cfg["profile_id"]
            or labels.get("org.opencontainers.image.revision") != commit
            or tag not in (info.get("RepoTags") or [])
        ):
            raise preview.PreviewError("refused_cleanup_of_unowned_image")
        engine.run(["image", "rm", tag])


def serve(
    *, state: Path, payload: dict, commit: str, result: dict, pilot: Pilot,
    authorize: Callable[..., bool], emit: Callable[[dict], None],
) -> None:
    """Authorize, stage, probe and periodically recheck one bound local attempt."""
    if not authorize():
        raise preview.PreviewError("wizard_preview_not_admitted")
    local = verified_generation(payload, source_commit=commit, state_root=state)
    attempt, profile = payload["attempt_id"], payload["profile_id"]
    source_tree = native._checked(["git", "rev-parse", f"{commit}^{{tree}}"],
                                  stage="exact_source_unavailable", cwd=ROOT).decode().strip()
    if local != result or local["status"] != "generated" or local["source_tree"] != source_tree:
        raise preview.PreviewError("wizard_preview_receipt_unverified")
    root, identifier = preview.verified_child(state, attempt, commit)
    child = root / "site"
    artifact = validate(child)
    if (
        identifier != profile or artifact["childId"] != local["child_id"]
        or artifact["baseCommit"] != commit
    ):
        raise preview.PreviewError("wizard_preview_child_unverified")
    cfg = {"attempt_id": attempt, "profile_id": profile, "name": payload["name"],
           "project": preview.project_name(attempt)}
    engine = preview.LocalEngine()
    native.validate_bases(engine, pilot.bases, commit)
    tags: list[str] = []
    started = False
    cleanup_pending = False
    try:
        images = native.build_child(engine, state, child, cfg, pilot.bases, commit,
                                    pilot.node_modules, tags)
        if not authorize():
            raise preview.PreviewError("wizard_preview_not_admitted")
        receipt = preview.start(state=state, attempt=attempt, source_commit=commit,
                                images=images, engine=engine)
        started = True
        endpoint = LOOPBACK.fullmatch(receipt.get("url", ""))
        if (receipt.get("status") != "started_unverified_pilot"
                or receipt.get("attempt_id") != attempt or receipt.get("profile_id") != profile
                or not endpoint or int(endpoint.group(1)) > 65535):
            raise preview.PreviewError("wizard_preview_binding_invalid")
        # Hold the ledger and membership share locks only for the final receipt,
        # never across a build or startup. Only the trusted local operator sees it.
        if not authorize(lambda: emit({
            "attemptId": attempt, "status": "generated", "previewReady": True,
            "previewUrl": receipt["url"], "scope": "local-operator-pilot",
        })):
            raise preview.PreviewError("wizard_preview_not_admitted")
        deadline = time.monotonic() + preview.MAX_PILOT_SECONDS
        while (remaining := deadline - time.monotonic()) > 0:
            time.sleep(min(CHECK_SECONDS, remaining))
            if not authorize():
                raise preview.PreviewError("wizard_preview_not_admitted")
    except preview.PreviewCleanupError:
        cleanup_pending = True
        raise
    finally:
        failure = sys.exc_info()[1]
        try:
            if started:
                preview.stop(state=state, attempt=attempt, source_commit=commit, engine=engine)
            if not cleanup_pending:
                _remove_images(engine, tags, cfg, commit)
        except (preview.PreviewError, OSError, ValueError, KeyError, TypeError) as exc:
            startup = failure if isinstance(failure, Exception) else preview.PreviewError(
                "wizard_preview_stopping"
            )
            raise preview.PreviewCleanupError(startup, exc) from exc
