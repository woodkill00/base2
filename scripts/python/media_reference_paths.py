"""Resolve the one previously approved Media frame without changing defaults."""
import re
from pathlib import Path

LEGACY_003 = "f41ab4b26180e4779da41e8b9222c8e166d95641942d5c808e1985fb7c6e2545"
APPROVED_003 = "78bc1e4fa7986e5957511b686e69a5f6026a33cbae1fe6d98fdf7a8d83580191"
PROJECT = "chromium-landscape-touch"
STATE = "media-library"
LOGICAL_003 = "sequence-media-library-003.png"
HEX = re.compile(r"[0-9a-f]{64}")


def manifest_profile_suffix(manifest: Path, binding: dict):
    """Accept only the default name or the exact binding's environment suffix."""
    project, state, environment = (binding[k] for k in ("project", "state", "environmentHash"))
    if (not re.fullmatch(r"[a-z0-9-]{1,60}", project)
            or not re.fullmatch(r"media-(?:detail-(?:ready|pending|deleted|restored)|picker|library)", state)
            or not HEX.fullmatch(environment)):
        raise ValueError("media-reference-scope-invalid")
    if manifest.name == f"sequence-{state}-{project}-linux.json":
        return None
    if manifest.name == f"sequence-{state}-env-{environment}-{project}-linux.json":
        return environment
    raise ValueError("media-reference-manifest-scope-mismatch")


def expected_media_frame_name(manifest: Path, binding: dict, frame_name: str, digest: str):
    """Resolve the reviewed physical path; downstream checks still validate bytes."""
    environment = manifest_profile_suffix(manifest, binding)
    state, project = binding["state"], binding["project"]
    if (not re.fullmatch(rf"sequence-{state}-(?:overview|[0-9]{{3}})[.]png", frame_name)
            or not HEX.fullmatch(digest)):
        raise ValueError("media-reference-frame-invalid")
    name = frame_name[:-4]
    if environment and (state, project, frame_name, digest) == (STATE, PROJECT, LOGICAL_003, APPROVED_003):
        name += f"-env-{environment}"
    return f"{name}-{project}-linux.png"
