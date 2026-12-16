"""Select one admissible hosted worker before approval I/O or package downloads."""
from __future__ import annotations

import json
import os
from pathlib import Path
import platform
import re
import sys

CATALOG = Path(".github/media-reference-release/authorization.json")
FIELDS = ("os", "osVersion", "architecture", "image", "kernel")
AUTH = {"approvalRunId", "approvalWorkflowId", "approvalHeadSha", "candidateCommit",
        "candidateTree", "evidenceRunId", "evidenceAttempt", "evidenceJobId", "evidenceHeadSha", "bundleSha256"}
OUTPUTS = {
    "approvalRunId": "approval_run", "approvalWorkflowId": "approval_workflow",
    "approvalHeadSha": "approval_head", "candidateCommit": "candidate_commit",
    "candidateTree": "candidate_tree", "evidenceRunId": "evidence_run",
    "evidenceAttempt": "evidence_attempt", "evidenceJobId": "evidence_job",
    "evidenceHeadSha": "evidence_head", "bundleSha256": "bundle_sha",
}
SAFE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,127}")
SHA40 = re.compile(r"[a-f0-9]{40}")
SHA64 = re.compile(r"[a-f0-9]{64}")


class Ineligible(ValueError):
    pass


def require(ok, reason):
    if not ok:
        raise Ineligible(reason)


def strict_pairs(pairs):
    x = dict(pairs)
    require(len(x) == len(pairs), "duplicate-catalog-key")
    return x


def fingerprint(value):
    require(isinstance(value, dict) and set(value) == set(FIELDS)
            and all(isinstance(v, str) and SAFE.fullmatch(v) for v in value.values()),
            "invalid-runner-fingerprint")
    return tuple(value[k] for k in FIELDS)


def authorization(value):
    require(isinstance(value, dict) and set(value) == AUTH, "invalid-runner-authorization")
    for key in ("approvalHeadSha", "candidateCommit", "candidateTree", "evidenceHeadSha"):
        require(isinstance(value[key], str) and SHA40.fullmatch(value[key]), "invalid-reviewed-commit")
    for key in ("approvalRunId", "approvalWorkflowId", "evidenceRunId", "evidenceAttempt", "evidenceJobId"):
        require(type(value[key]) is int and 0 < value[key] < 2**63, "invalid-reviewed-run")
    require(isinstance(value["bundleSha256"], str) and SHA64.fullmatch(value["bundleSha256"]),
            "invalid-reviewed-bundle-digest")
    return value


def inspect(catalog, observed):
    target = fingerprint(observed)
    require(isinstance(catalog, dict) and set(catalog) == {"schemaVersion", "profiles"}
            and type(catalog["schemaVersion"]) is int and catalog["schemaVersion"] == 1
            and isinstance(catalog["profiles"], list) and 0 < len(catalog["profiles"]) <= 16,
            "invalid-runner-catalog")
    profiles = {}
    for entry in catalog["profiles"]:
        require(isinstance(entry, dict) and set(entry) == {"worker", "authorization"},
                "invalid-runner-profile")
        identity = fingerprint(entry["worker"])
        require(identity not in profiles, "ambiguous-runner-profile")
        profiles[identity] = authorization(entry["authorization"])
    return profiles.get(target), [dict(zip(FIELDS, key, strict=True)) for key in sorted(profiles)]


def read_catalog(root):
    directory = root
    require(not directory.is_symlink() and directory.is_dir(), "invalid-runner-catalog-parent")
    for name in CATALOG.parts[:-1]:
        directory = directory / name
        require(directory.is_dir() and not directory.is_symlink(), "invalid-runner-catalog-parent")
    path = directory / CATALOG.name
    require(path.is_file() and not path.is_symlink() and 0 < path.stat().st_size <= 32 * 1024,
            "invalid-runner-catalog-file")
    return json.loads(path.read_bytes(), object_pairs_hook=strict_pairs)


def observe():
    require(os.environ.get("GITHUB_ACTIONS") == "true"
            and os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted", "not-a-github-hosted-worker")
    release = platform.freedesktop_os_release()
    return dict(os=release["ID"], osVersion=release["VERSION_ID"],
                architecture=platform.machine(), image=os.environ.get("ImageVersion",""),
                kernel=platform.release())


def main():
    try:
        observed = observe()
        selection, catalog = inspect(read_catalog(Path(os.environ["GITHUB_WORKSPACE"])), observed)
        payload = dict(stage="visual-runner-eligibility", expected=catalog, observed=observed,
                       status="eligible" if selection else "unqualified", nativeVerdict="not-run")
        print(json.dumps(payload,sort_keys=True,ensure_ascii=True),flush=True)
        require(selection is not None,"runner-fingerprint-not-reviewed")
        with open(os.environ["GITHUB_OUTPUT"],"a",encoding="ascii") as stream:
            print(f"runner_image={observed['image']}",file=stream)
            print(f"runner_kernel={observed['kernel']}",file=stream)
            for key,name in OUTPUTS.items():
                print(f"{name}={selection[key]}",file=stream)
    except (Ineligible,OSError,KeyError,ValueError) as exc:
        reason = str(exc) if isinstance(exc,Ineligible) else type(exc).__name__
        print(f"::error::Visual runner eligibility blocked: {reason}. No packages, build, or tests started.",
              file=sys.stderr)
        return 2
    return 0


if __name__=="__main__":
    sys.exit(main())
