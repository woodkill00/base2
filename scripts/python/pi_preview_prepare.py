"""Prepare a Base2 descriptor from a trusted local Git repository and a plain Git tar."""
import hashlib
from pathlib import Path
import re
import subprocess
import tempfile

from digital_ocean.scripts.python.full_preview_live import FullPreviewLaunchError, _checked_archive
from digital_ocean.scripts.python.full_preview_policy import SITE_PROFILES
from .pi_preview_descriptor import issue
from .pi_preview_payload import MAX_PAYLOAD_BYTES
from .pi_preview_status import canonical


def _git(repo, *args, stdout=subprocess.PIPE):
    # Never fetch missing objects or allow replacement commits to change the export.
    try:
        return subprocess.run(
            ["git", "--no-optional-locks", "--no-replace-objects", *args],
            cwd=repo, check=True, stdin=subprocess.DEVNULL, stdout=stdout,
            stderr=subprocess.DEVNULL, timeout=120, env=_git_environment(),
        ).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError("local Git release input unavailable") from exc


def _git_environment():
    import os
    return {"PATH": os.defpath, "GIT_NO_LAZY_FETCH": "1", "GIT_TERMINAL_PROMPT": "0",
            "GIT_ALLOW_PROTOCOL": "", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}


def _export_digest(repo, source):
    # An unlinked, private file keeps memory bounded and permits a Git timeout.
    with tempfile.TemporaryFile() as exported:
        _git(repo, "archive", "--format=tar", source, stdout=exported)
        exported.seek(0)
        return hashlib.file_digest(exported, "sha256").hexdigest()


def prepare(archive, *, repo, source, tree, site, profile_sha256, issued, expires, private_key):
    """Return (claims, signed descriptor bytes). The caller owns all trust decisions."""
    if (site not in SITE_PROFILES or any(
            type(value) is not str or not re.fullmatch("[a-f0-9]{40}", value)
            for value in (source, tree))
            or type(profile_sha256) is not str or not re.fullmatch("[a-f0-9]{64}", profile_sha256)):
        raise ValueError("invalid Base2 release scope")
    path = Path(archive)
    if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size <= MAX_PAYLOAD_BYTES:
        raise ValueError("invalid release archive")
    before = path.stat()
    try:
        digest = _checked_archive(path, site, profile_sha256, source_commit=source)
    except FullPreviewLaunchError as exc:
        raise ValueError("release archive does not match approved commit and profile") from exc
    if _git(repo, "rev-parse", "--verify", source + "^{tree}").strip() != tree.encode():
        raise ValueError("release tree mismatch")
    if digest != _export_digest(repo, source):
        raise ValueError("archive differs from canonical Git export")
    after = path.stat()
    if (before.st_dev, before.st_ino, before.st_ctime_ns) != (
            after.st_dev, after.st_ino, after.st_ctime_ns):
        raise ValueError("archive changed during release preparation")
    release = dict(source=source, tree=tree, site=site, profile_sha256=profile_sha256,
                   payload_sha256=digest, size=before.st_size)
    claims = dict(release, manifest_sha256=hashlib.sha256(canonical(release)).hexdigest(),
                  issued=issued, expires=expires)
    return claims, issue(claims, private_key)
