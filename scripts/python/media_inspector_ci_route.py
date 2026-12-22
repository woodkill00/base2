"""Bind the Security inspector profile to the exact GitHub event and checkout.

This is configuration/identity evidence, not a native runtime or release verdict.
Only the owner's same-repository test/mediainfo push or main-target PR is eligible.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys

REPO = "woodkill00/base2"
BRANCH = "test/mediainfo"
PUSH_REF = "refs/heads/" + BRANCH
PR_ACTIONS = {"opened", "reopened", "synchronize", "ready_for_review"}
SHA = re.compile(r"[0-9a-f]{40}")
IMAGE = re.compile(r"sha256:[0-9a-f]{64}")
NUMERIC = re.compile(r"[1-9][0-9]{0,19}")
EVENT_MAX_BYTES = 25 * 1024 * 1024
RECEIPT_MAX_BYTES = 8192
ROUTE_FILE = "base2-media-inspector-route.json"
BINDING_FILE = "base2-media-inspector-binding.json"


class RouteFailure(ValueError):
    pass


def require(predicate, reason):
    if not predicate:
        raise RouteFailure(reason)


def strict_object(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "route-json-duplicate")
        result[key] = value
    return result


def read_json(path, maximum):
    try:
        with Path(path).open("rb") as stream:
            data = stream.read(maximum + 1)
        require(0 < len(data) <= maximum, "route-json-size")
        value = json.loads(data, object_pairs_hook=strict_object)
    except (OSError, UnicodeError, json.JSONDecodeError, TypeError) as exc:
        raise RouteFailure("route-json-read") from exc
    require(isinstance(value, dict), "route-json-shape")
    return value


def text_field(value):
    return (isinstance(value, str) and 0 < len(value) <= 1024
            and all(32 < ord(ch) != 127 for ch in value))


def sha(value):
    return isinstance(value, str) and SHA.fullmatch(value) is not None


def git_read(repo, *args):
    try:
        result = subprocess.run(
            ["git", "-C", str(repo), *args], capture_output=True, text=True,
            timeout=15, check=False,
        )
    except (OSError, UnicodeError, subprocess.TimeoutExpired) as exc:
        raise RouteFailure("route-git-read") from exc
    require(result.returncode == 0 and len(result.stdout) <= 65536, "route-git-read")
    return result.stdout.strip()


def route(repo, env):
    require(env.get("GITHUB_ACTIONS") == "true", "route-not-actions")
    name, ref, source, repository = (env.get(key) for key in (
        "GITHUB_EVENT_NAME", "GITHUB_REF", "GITHUB_SHA", "GITHUB_REPOSITORY"))
    run, attempt = env.get("GITHUB_RUN_ID", ""), env.get("GITHUB_RUN_ATTEMPT", "")
    require(name in {"push", "pull_request", "schedule"}, "route-unsupported-event")
    require(text_field(ref) and text_field(repository) and sha(source)
            and NUMERIC.fullmatch(run) and NUMERIC.fullmatch(attempt), "route-env-identity")
    require(git_read(repo, "rev-parse", "--verify", "HEAD^{commit}") == source,
            "route-checkout-source")
    tree = git_read(repo, "rev-parse", "--verify", "HEAD^{tree}")
    require(sha(tree), "route-checkout-tree")
    head, base, head_ref, base_ref, number, draft = source, None, None, None, None, None
    profile = "ffmpeg"
    required_release = False
    if name in {"push", "pull_request"}:
        event = read_json(env.get("GITHUB_EVENT_PATH", ""), EVENT_MAX_BYTES)
        event_repo = event.get("repository")
        require(isinstance(event_repo, dict) and event_repo.get("full_name") == repository,
                "route-event-repository")
        if name == "push":
            require(ref.startswith("refs/heads/") and event.get("ref") == ref
                    and event.get("after") == source and event.get("deleted") is False,
                    "route-push-identity")
            head_ref = ref.removeprefix("refs/heads/")
            if repository == REPO and ref == PUSH_REF:
                profile = "mediainfo"
        else:
            pr = event.get("pull_request")
            require(isinstance(pr, dict) and event.get("action") in PR_ACTIONS, "route-pr-action")
            number, draft = event.get("number"), pr.get("draft")
            require(type(number) is int and number > 0 and pr.get("number") == number
                    and type(draft) is bool and ref == f"refs/pull/{number}/merge",
                    "route-pr-ref")
            h, b = pr.get("head"), pr.get("base")
            require(isinstance(h, dict) and isinstance(b, dict), "route-pr-shape")
            head, base, head_ref, base_ref = h.get("sha"), b.get("sha"), h.get("ref"), b.get("ref")
            hr, br = h.get("repo"), b.get("repo")
            require(sha(head) and sha(base) and head != base and head != source and base != source
                    and text_field(head_ref) and text_field(base_ref)
                    and env.get("GITHUB_HEAD_REF") == head_ref and env.get("GITHUB_BASE_REF") == base_ref
                    and isinstance(hr, dict) and text_field(hr.get("full_name"))
                    and isinstance(br, dict) and br.get("full_name") == repository,
                    "route-pr-identity")
            # GitHub's merge ref is the exact integration revision, not head-only.
            # The checkout has depth 2: both direct parents must be present and
            # equal the event's base/head (in that order). No live branch lookup.
            require(git_read(repo, "rev-list", "--parents", "-n", "1", "HEAD").split()
                    == [source, base, head], "route-pr-parents")
            require(git_read(repo, "rev-parse", "--verify", base + "^{commit}") == base
                    and git_read(repo, "rev-parse", "--verify", head + "^{commit}") == head,
                    "route-pr-parent-objects")
            required_release = base_ref == "main" and not draft
            if repository == REPO and hr.get("full_name") == REPO and head_ref == BRANCH:
                require(base_ref == "main", "route-mediainfo-target")
                profile = "mediainfo"
    else:
        # Schedule continues to be ordinary FFmpeg, from the checked-out default branch.
        require(ref.startswith("refs/heads/"), "route-schedule-ref")
        head_ref = ref.removeprefix("refs/heads/")
    return {
        "schemaVersion": 1, "proofKind": "configuration_only", "profile": profile,
        "repository": repository, "event": name, "ref": ref, "runId": run, "runAttempt": attempt,
        "sourceCommit": source, "sourceTree": tree, "headCommit": head, "baseCommit": base,
        "headRef": head_ref, "baseRef": base_ref, "pullRequestNumber": number, "draft": draft,
        "requiredReleasePath": required_release,
    }


def write_new_json(path, value):
    # Fail if this run's receipt exists already; do not accept stale evidence.
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, sort_keys=True, separators=(",", ":"))
            stream.write("\n")
    except OSError as exc:
        raise RouteFailure("route-receipt-write") from exc


def require_receipt(current, path):
    saved = read_json(path, RECEIPT_MAX_BYTES)
    require(json.dumps(saved, sort_keys=True) == json.dumps(current, sort_keys=True),
            "route-receipt-mismatch")


def run(mode, repo, env, image=None):
    current = route(repo, env)
    directory = Path(env.get("RUNNER_TEMP", ""))
    require(directory.is_absolute() and directory.is_dir(), "route-temp-directory")
    receipt, binding = directory / ROUTE_FILE, directory / BINDING_FILE
    if mode == "select":
        require(image is None, "route-select-image")
        require(not git_read(repo, "status", "--porcelain=v1", "--untracked-files=all"),
                "route-dirty-checkout")
        write_new_json(receipt, current)
        output = Path(env.get("GITHUB_OUTPUT", ""))
        require(output.is_absolute() and output.is_file(), "route-output-path")
        with output.open("a", encoding="utf-8") as stream:
            stream.write("profile=" + current["profile"] + "\n")
        return current
    require(current["profile"] == "mediainfo", "route-mediainfo-required")
    require_receipt(current, receipt)
    if image is not None:
        require(isinstance(image, str) and IMAGE.fullmatch(image), "route-image-id")
        expected = {**current, "imageId": image}
        if mode == "bind-image":
            write_new_json(binding, expected)
        else:
            require_receipt(expected, binding)
    else:
        require(mode == "require", "route-bind-image-required")
    return current


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("select", "require", "bind-image"))
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--image")
    args = parser.parse_args()
    try:
        run(args.mode, args.repo, os.environ, args.image)
    except (RouteFailure, OSError, TypeError, ValueError) as exc:
        reason = str(exc) if isinstance(exc, RouteFailure) else "route-local-execution"
        print(f"::error::Media inspector route rejected ({reason})", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
