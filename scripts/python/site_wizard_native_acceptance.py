#!/usr/bin/env python3
"""Explicit synthetic-only M1 acceptance on an authorized local Docker host."""
from __future__ import annotations

import argparse
import base64
import hashlib
import http.client
import json
import os
import re
import selectors
import shutil
import ssl
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

# Invoked as a module from the exact checkout; no ambient production environment.
from scripts.python import site_wizard_preview as preview
from scripts.python.site_wizard_runner import ROOT, execute_generation
from scripts.python.validate_generated_site import validate

APP_ROLES = {"api": "/app/api/site_profiles", "django": "/app/site_profiles",
             "web": "/usr/share/nginx/html"}
SCOPE = "wizard-native-synthetic"


class AcceptanceError(ValueError):
    """Synthetic fixture failed at the named stage."""


class CleanupPending(AcceptanceError):
    """Keep owner-private launch files available for manual recovery."""

    def __init__(self, directory: Path, attempts: list[str], startup: BaseException | None):
        super().__init__("native_cleanup_pending")
        self.directory = directory
        self.attempts = attempts
        self.startup = preview.safe_failure(startup) if startup else None


def case(name: str) -> dict[str, str]:
    if name not in {"a", "b"}:
        raise AcceptanceError("unknown_fixture")
    attempt = uuid.uuid4()
    profile = f"pilot-{name}-{attempt.hex[:12]}"
    return {
        "attempt_id": str(attempt), "profile_id": profile,
        "project": preview.project_name(str(attempt)),
        "fixture": f"Synthetic Gallery {name.upper()}",
        "email": f"{profile}@example.test",
    }


def _checked(command: list[str], *, stage: str, cwd: Path, env: dict | None = None,
             input: bytes | None = None, timeout: int = 25) -> bytes:
    try:
        return subprocess.run(command, cwd=cwd, env=env, input=input, capture_output=True,
                              check=True, timeout=timeout).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        raise AcceptanceError(stage) from exc


def _inspect(engine: preview.LocalEngine, image: str) -> dict:
    try:
        obj, = json.loads(engine.run(["image", "inspect", image]))
    except (ValueError, TypeError) as exc:
        raise AcceptanceError("missing_local_base_image") from exc
    return obj


def _base_ref(role: str, value: object, commit: str) -> str:
    if isinstance(value, str) and preview.IMAGE.fullmatch(value):
        return value
    if (role in APP_ROLES and isinstance(value, dict) and set(value) == {"ref", "id"}
            and value["ref"] == f"base2-wizard-native-base-{role}:{commit}"
            and isinstance(value["id"], str)
            and re.fullmatch(r"sha256:[a-f0-9]{64}", value["id"])):
        return value["ref"]
    raise AcceptanceError("expected_six_pinned_base_images")


def validate_bases(engine: preview.LocalEngine, bases: dict, commit: str) -> None:
    if not isinstance(bases, dict) or set(bases) != preview.IMAGE_ROLES:
        raise AcceptanceError("expected_six_pinned_base_images")
    resolved = {role: _base_ref(role, value, commit) for role, value in bases.items()}
    for role, image in resolved.items():
        info = _inspect(engine, image)
        value = bases[role]
        pinned = (preview._matches_repo_digest(info, image) if isinstance(value, str)
                  else info.get("Id") == value["id"] and image in (info.get("RepoTags") or []))
        if not pinned:
            raise AcceptanceError("missing_pinned_local_base_digest")
        labels = info["Config"].get("Labels") or {}
        if role in APP_ROLES and labels.get("org.opencontainers.image.revision") != commit:
            raise AcceptanceError("base_image_source_mismatch")


def _image_context(child: Path, workspace: Path, role: str, base: str) -> Path:
    context = workspace / role
    context.mkdir(mode=0o700)
    source = child / "react-app" / "build" if role == "web" else child / role / "site_profiles"
    target = APP_ROLES[role]
    generated = context / "generated"
    shutil.copytree(source, generated)
    if role == "web":
        # Vite inherits the harness's private umask. Docker COPY preserves mode
        # but installs as root; the nginx worker must traverse/read these assets.
        # Keep the build context and fixtures private, and only normalize the
        # copied web assets that the generated image is intended to serve.
        for folder, _, files in os.walk(generated):
            directory = Path(folder)
            directory.chmod(0o755)
            for name in files:
                (directory / name).chmod(0o644)
    (context / "Dockerfile").write_text(f"FROM {base}\nCOPY generated/ {target}/\n")
    return context


def build_child(engine: preview.LocalEngine, state: Path, child: Path, cfg: dict,
                bases: dict, commit: str, deps: Path, owned_tags: list[str]) -> dict:
    node = shutil.which("node")
    if not node or not deps.is_dir():
        raise AcceptanceError("local_node_dependencies_unavailable")
    app = child / "react-app"
    if (deps.parent / "package-lock.json").read_bytes() != (app / "package-lock.json").read_bytes():
        raise AcceptanceError("local_node_dependencies_lock_mismatch")
    if not (deps / "vite/bin/vite.js").is_file():
        raise AcceptanceError("local_vite_unavailable")
    (app / "node_modules").symlink_to(deps, target_is_directory=True)
    result = dict(bases)
    env = {"PATH": os.defpath, "HOME": str(state), "CI": "true",
           "VITE_SITE_PROFILE": cfg["profile_id"], "VITE_LAYOUT109_PREVIEW": "true",
           "VITE_VOLCANO110_PREVIEW": "true", "VITE_SITE_CSRF_COOKIE": cfg["project"] + "_csrf"}
    try:
        _checked([node, str(deps / "vite/bin/vite.js"), "build"], cwd=app, env=env,
                 stage="generated_child_vite_build_failed", timeout=90)
        web = json.loads((app / "build/site-profile.json").read_text())
        if web["siteId"] != cfg["profile_id"] or web["name"] != cfg["name"]:
            raise AcceptanceError("generated_web_identity_mismatch")
        with tempfile.TemporaryDirectory(prefix="image-contexts-", dir=state) as temporary:
            for role in sorted(APP_ROLES):
                path = _image_context(child, Path(temporary), role, _base_ref(role, bases[role], commit))
                suffix = cfg["project"].removeprefix("base2w-")
                name = f"base2-wizard-{role}:{suffix}"
                if engine.run(["image", "ls", "--quiet", "--filter", f"reference={name}"]):
                    raise AcceptanceError("local_owned_image_tag_collision")
                labels = [
                    "--label", f"org.opencontainers.image.revision={commit}",
                    "--label", f"dev.base2.preview.profile={cfg['profile_id']}",
                    "--label", f"dev.base2.preview.acceptance={cfg['attempt_id']}",
                ]
                if role == "web":
                    labels += ["--label", f"dev.base2.preview.csrf={cfg['project']}_csrf"]
                try:
                    engine.run(["build", "--network", "none", "--pull=false", "--tag", name,
                                *labels, str(path)], timeout=150)
                except preview.EngineError as exc:
                    exc.diagnostic["stage"] = f"build_{role}_child_image"
                    raise
                owned_tags.append(name)
                result[role] = {"ref": name, "id": _inspect(engine, name)["Id"]}
    finally:
        (app / "node_modules").unlink()
        shutil.rmtree(app / "build", ignore_errors=True)
    return result


def _sql(engine: preview.LocalEngine, state: Path, cfg: dict, query: str) -> str:
    attempt, project = cfg["attempt_id"], cfg["project"]
    preview._objects(engine, project, attempt)
    launch = state / attempt / "preview"
    return engine.run([
        *preview._compose(launch, project), "exec", "-T", "postgres", "psql",
        "--username", "base2_owner", "--dbname", "base2_preview", "-Atq",
        "-v", "ON_ERROR_STOP=1", "-c", query,
    ], timeout=15)


def _synthetic_rows(engine: preview.LocalEngine, state: Path, cfg: dict) -> None:
    record_id = uuid.uuid4()
    profile, title = cfg["profile_id"], cfg["fixture"]
    # Both identifiers come exclusively from the synthetic case function.
    attempt_hex = uuid.UUID(cfg["attempt_id"]).hex
    if profile not in {"pilot-a-" + attempt_hex[:12], "pilot-b-" + attempt_hex[:12],
                        "pilot-" + attempt_hex}:
        raise AcceptanceError("unsafe_fixture_scope")
    if title not in {"Synthetic Gallery A", "Synthetic Gallery B"}:
        raise AcceptanceError("unsafe_fixture_identity")
    _sql(engine, state, cfg, f"""
      INSERT INTO sitecontent_contentrecord
      (id,site_id,content_type,slug,title,excerpt,body,metadata,state,
       sitemap_include,search_visible,version,schedule_timezone,schema_version,
       values,created_at,updated_at,published_at)
      VALUES ('{record_id}','{profile}','gallery-item','native-wizard-test','{title}',
              'Synthetic preview item','Fixture content','{{}}','published',
              FALSE,TRUE,1,'',1,'{{}}',NOW(),NOW(),NOW());
    """)


def _verify_contact(engine: preview.LocalEngine, state: Path, cfg: dict) -> None:
    profile, email = cfg["profile_id"], cfg["email"]
    row = _sql(engine, state, cfg, f"""
      SELECT COUNT(*) FILTER (WHERE s.site_id='{profile}' AND s.form_key='contact'
       AND s.payload->>'email'='{email}' AND s.status='queued'
       AND o.adapter='disabled' AND o.status='queued' AND o.attempts=0),
       COUNT(*)
      FROM sitecontent_formsubmission AS s
      JOIN sitecontent_formdeliveryoutbox AS o ON o.submission_id=s.id;
    """)
    if row != "1|1":
        raise AcceptanceError("contact_or_disabled_delivery_not_proven")


def _spki(cert: Path) -> str:
    root = cert.parent
    public = _checked(["openssl", "x509", "-in", str(cert), "-pubkey", "-noout"],
                      cwd=root, stage="local_certificate_parse_failed")
    der = _checked(["openssl", "pkey", "-pubin", "-outform", "DER"], cwd=root, input=public,
                   stage="local_certificate_key_parse_failed")
    return base64.b64encode(hashlib.sha256(der).digest()).decode()


def _reject_peer(site: dict, password: str) -> None:
    port = int(site["url"].rstrip("/").rsplit(":", 1)[1])
    auth = base64.b64encode(f"owner:{password}".encode()).decode()
    conn = http.client.HTTPSConnection("127.0.0.1", port, timeout=5,
        context=ssl.create_default_context(cafile=site["certificate"]))
    try:
        conn.request("GET", "/gallery", headers={"Authorization": "Basic " + auth})
        if conn.getresponse().status != 401:
            raise AcceptanceError("peer_authorization_not_isolated")
    finally:
        conn.close()


def _phase(process: subprocess.Popen, expected: str) -> None:
    with selectors.DefaultSelector() as selector:
        selector.register(process.stdout, selectors.EVENT_READ)
        if not selector.select(timeout=60):
            raise AcceptanceError("native_browser_phase_timeout")
    if process.stdout.readline() != (expected + "\n").encode():
        raise AcceptanceError("native_browser_phase_failed")


def _browser(engine: preview.LocalEngine, state: Path, cases: list, commit: str,
             deps: Path, active: list, *, stop_first=None) -> None:
    # Copy outside the browser helper source into a dedicated private Node scope.
    ephemeral = state / "browser"
    ephemeral.mkdir(mode=0o700)
    helper = ephemeral / "site-wizard-native.mjs"
    shutil.copyfile(ROOT / "react-app/e2e/journeys/site-wizard-native.mjs", helper)
    (ephemeral / "node_modules").symlink_to(deps, target_is_directory=True)
    node = shutil.which("node")
    if not node:
        raise AcceptanceError("local_node_dependencies_unavailable")
    env = {"PATH": os.defpath, "HOME": str(Path.home()), "CI": "true"}
    if os.environ.get("PLAYWRIGHT_BROWSERS_PATH"):
        env["PLAYWRIGHT_BROWSERS_PATH"] = os.environ["PLAYWRIGHT_BROWSERS_PATH"]
    with subprocess.Popen([node, str(helper)], cwd=ephemeral, env=env, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0) as p:
        try:
            p.stdin.write((json.dumps({"sites": cases}) + "\n").encode())
            _phase(p, "ready_to_stop_first")
            for cfg in cases:
                _verify_contact(engine, state, cfg)
            first = cases[0]["attempt_id"]
            if stop_first is None:
                preview.stop(state=state, attempt=first, source_commit=commit, engine=engine)
            else:
                stop_first(first)
            active.remove(first)
            p.stdin.write(b"first_stopped\n")
            _phase(p, "selective_stop_verified")
            if p.wait(timeout=20) != 0:
                raise AcceptanceError("native_browser_failed")
        finally:
            if p.poll() is None:
                p.kill()
                p.wait(timeout=10)


def run(commit: str, deps: Path, bases: dict) -> dict:
    if commit != _checked(["git", "rev-parse", "HEAD"], stage="exact_source_unavailable",
                           cwd=ROOT).decode().strip():
        raise AcceptanceError("exact_checkout_required")
    if _checked(["git", "status", "--porcelain", "--untracked-files=no"],
                stage="exact_source_unavailable", cwd=ROOT).strip():
        raise AcceptanceError("exact_clean_checkout_required")
    engine = preview.LocalEngine()
    validate_bases(engine, bases, commit)
    state = Path(tempfile.mkdtemp(prefix="base2-wizard-native-")).resolve()
    active, tags, cases, candidates = [], [], [], []
    try:
        for name in ("a", "b"):
            cfg = case(name)
            candidates.append(cfg["attempt_id"])
            cfg["name"] = f"Synthetic Studio {name.upper()}"
            job = {key: cfg[key] for key in ("attempt_id", "profile_id", "name")}
            generated = execute_generation({**job, "description": "An isolated synthetic studio fixture.",
                "theme": "obsidian" if name == "a" else "volcanic",
                "modules": ["gallery", "forms"]}, source_commit=commit, state_root=state)
            if generated["status"] != "generated":
                raise AcceptanceError("native_fixture_generation_failed")
            attempt_root = state / cfg["attempt_id"]
            child = attempt_root / "site"
            if validate(child)["baseCommit"] != commit:
                raise AcceptanceError("native_fixture_provenance_mismatch")
            images = build_child(engine, state, child, cfg, bases, commit, deps, tags)
            try:
                result = preview.start(state=state, attempt=cfg["attempt_id"], source_commit=commit,
                                       images=images, engine=engine)
            except preview.EngineError as exc:
                exc.diagnostic["stage"] = f"start_synthetic_preview_{name}"
                raise
            active.append(cfg["attempt_id"])
            certificate = attempt_root / "preview/edge.crt"
            cfg.update(url=result["url"], spki=_spki(certificate), certificate=str(certificate),
                       password=(attempt_root / "preview/owner-password.txt").read_text().strip())
            _synthetic_rows(engine, state, cfg)
            cases.append(cfg)
        _reject_peer(cases[0], cases[1]["password"])
        _reject_peer(cases[1], cases[0]["password"])
        _browser(engine, state, cases, commit, deps, active)
    finally:
        startup_failure = sys.exc_info()[1]
        pending = []
        for attempt in candidates:
            if not (state / attempt / "preview").exists():
                continue
            try:
                preview.stop(state=state, attempt=attempt, source_commit=commit, engine=engine)
            except (OSError, ValueError):
                pending.append(attempt)
        if pending:
            raise CleanupPending(state, pending, startup_failure)
        try:
            for tag in tags:
                info = _inspect(engine, tag)
                marked = (info["Config"].get("Labels") or {}).get("dev.base2.preview.acceptance")
                if tag.endswith(":" + str(marked).replace("-", "")):
                    engine.run(["image", "rm", tag])
                else:
                    raise AcceptanceError("refused_cleanup_of_unowned_image")
        finally:
            shutil.rmtree(state)
    return {"status": "passed", "scope": SCOPE, "source_commit": commit,
            "verified_previews": 2, "external_deliveries": 0}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="store_true", help="explicitly create two isolated synthetic local previews")
    parser.add_argument("--source-commit")
    parser.add_argument("--node-modules", type=Path)
    parser.add_argument("--pinned-base-images", type=Path)
    args = parser.parse_args()
    if not args.run:
        print(json.dumps({"status": "plan_only", "scope": SCOPE, "native_resources_created": 0}))
        return 0
    try:
        if not args.source_commit or not args.node_modules or not args.pinned_base_images:
            raise AcceptanceError("native_acceptance_prerequisites_required")
        if args.pinned_base_images.stat().st_size > 4096:
            raise AcceptanceError("pinned_image_config_too_large")
        result = run(args.source_commit, args.node_modules.resolve(),
                     json.loads(args.pinned_base_images.read_bytes()))
    except CleanupPending as exc:
        print(json.dumps({"status": "failed", "error_code": str(exc),
                          "owner_private_recovery_directory": str(exc.directory),
                          "attempt_ids": exc.attempts, "first_failure": exc.startup}))
        return 2
    except (preview.EngineError, preview.PreviewCleanupError) as exc:
        print(json.dumps({"status": "failed", **preview.safe_failure(exc)}, sort_keys=True))
        return 2
    except (AcceptanceError, preview.PreviewError) as exc:
        print(json.dumps({"status": "failed", "error_code": str(exc)}))
        return 2
    except (OSError, KeyError, ValueError, subprocess.SubprocessError):
        print(json.dumps({"status": "failed", "error_code": "native_acceptance_unavailable"}))
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
