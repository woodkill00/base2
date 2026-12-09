#!/usr/bin/env python3
"""Profile/build-input adapter for the isolated M3 browser fixture; never starts services."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

APP_COMMIT = "0d970ccecc97e8783e28e5e7273431723f0f1285"
APP_TREE = "77f02b5b1a571c56b8c3699a2ef9bdf6723fdc57"
OFFICIAL_PARENT = "5950da014f14f935c31727b590d5cd687897e554"
TARGETS = ("api/site_profiles", "django/site_profiles", "react-app/src/config/generated")
SITE_A = "lead-e2e-m3-a"
SITE_B = "lead-e2e-m3-b"
VARIANTS = (
    ("a-on", SITE_A, True, "m3_a_on"),
    ("b-on", SITE_B, True, "m3_b_on"),
    ("a-off", SITE_A, False, "m3_a_off"),
)


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def stable(data):
    return json.dumps(data, sort_keys=True, indent=2) + "\n"


def quiet(args, *, cwd, stage, max_bytes=32768):
    env = {"PATH": os.defpath, "LC_ALL": "C.UTF-8", "PYTHONDONTWRITEBYTECODE": "1"}
    with TemporaryDirectory(prefix="m3-profile-receipt-") as directory:
        result = Path(directory) / "result"
        with result.open("xb") as output:
            proc = subprocess.run(args, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                  stdout=output, stderr=subprocess.DEVNULL, timeout=45, check=False)
        if proc.returncode or result.stat().st_size > max_bytes:
            raise RuntimeError(stage)
        return result.read_bytes()


def assert_exact_worktree(app):
    if app.is_symlink() or not app.is_dir():
        raise RuntimeError("m3_invalid_checkout")
    expected_git = (
        (["rev-parse", "HEAD"], APP_COMMIT),
        (["rev-parse", "HEAD^{tree}"], APP_TREE),
        (["rev-parse", "HEAD^"], OFFICIAL_PARENT),
        (["status", "--porcelain", "--untracked-files=all"], ""),
    )
    for args, expected in expected_git:
        actual = quiet(["git", *args], cwd=app, stage="m3_checkout_error").decode().strip()
        if actual != expected:
            raise RuntimeError("m3_unexpected_checkout")


def compile_synthetic(root):
    canonical = root / "site_profiles"
    template_path = canonical / "journey-reference.json"
    before = template_path.read_bytes()
    template = json.loads(before)
    if template["siteId"] != "journey-reference":
        raise RuntimeError("m3_wrong_profile_template")
    for suffix, identifier in (("A", SITE_A), ("B", SITE_B)):
        profile = json.loads(before)
        profile.update(siteId=identifier, slug=identifier, name=f"Synthetic Lead Inbox {suffix}",
                       legalName=f"Synthetic Lead Inbox {suffix}",
                       domains=[{"host": f"{identifier}.invalid", "kind": "canonical"}])
        profile["seo"].update(titleTemplate=f"%s · Synthetic Lead Inbox {suffix}", indexing="deny")
        with (canonical / f"{identifier}.json").open("x", encoding="utf-8") as handle:
            handle.write(stable(profile))
    compiler = root / "scripts/python/generate_site_profiles.py"
    built = json.loads(quiet([sys.executable, str(compiler)], cwd=root, stage="m3_profile_compile"))
    checked = json.loads(quiet([sys.executable, str(compiler), "--check"], cwd=root,
                               stage="m3_profile_check"))
    if built != checked or template_path.read_bytes() != before:
        raise RuntimeError("m3_profile_replay_mismatch")
    evidence = {}
    for identifier in (SITE_A, SITE_B):
        digest = built["profiles"][identifier]
        expected = read(canonical / f"{identifier}.json")
        for destination in TARGETS:
            path = root / destination
            index = read(path / "index.json")
            profile = read(path / f"{identifier}.json")
            if (index["defaultProfile"] != "ember-studio" or index["profiles"][identifier] != digest
                or profile != expected or not {"forms", "accounts"}.issubset(
                    {entry["id"] for entry in profile["modules"] if entry["enabled"]})):
                raise RuntimeError("m3_profile_binding_mismatch")
        evidence[identifier] = digest
    if len(set(evidence.values())) != 2:
        raise RuntimeError("m3_profile_identity_collision")
    lanes = [
        {"lane": lane, "site": identifier, "profile_digest": evidence[identifier],
         "web": {"VITE_SITE_PROFILE": identifier, "VITE_BASE2_LEAD_INBOX": str(enabled).lower(),
                 "VITE_SITE_CSRF_COOKIE": cookie + "_csrf"},
         "api": {"SITE_PROFILE": identifier, "BASE2_LEAD_INBOX_SITES": identifier if enabled else "",
                 "BASE2_EMAIL_ADAPTER": "disabled", "CSRF_COOKIE_NAME": cookie + "_csrf",
                 "SESSION_COOKIE_NAME": cookie + "_session"}}
        for lane, identifier, enabled, cookie in VARIANTS
    ]
    return {"scope": "isolated_profile_inputs_only", "app_tree": APP_TREE,
            "profile_digests": evidence, "lanes": lanes, "browser_ran": False}


def main():
    # Runner supplies a freshly detached *disposable* worktree and a private result path.
    # Caller owns cleanup of this worktree, which includes all partial compiler output.
    if len(sys.argv) != 3 or os.environ.get("BASE2_M3_DISPOSABLE_PROFILE_INPUTS") != "1":
        raise RuntimeError("m3_disposable_profile_opt_in_required")
    app, receipt = (Path(value).absolute() for value in sys.argv[1:])
    if (app != app.resolve() or not app.is_relative_to("/tmp") or app.stat().st_uid != os.getuid()
        or app.stat().st_mode & 0o077 or receipt.parent != app.parent
        or not receipt.name.startswith("m3-profile-inputs-")):
        raise RuntimeError("m3_unowned_profile_worktree")
    assert_exact_worktree(app)
    evidence = compile_synthetic(app)
    with receipt.open("x", encoding="utf-8") as output:
        output.write(stable(evidence))


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError, KeyError, subprocess.TimeoutExpired):
        print("m3-disposable-profile-adapter-failed", file=sys.stderr)
        raise SystemExit(1)
