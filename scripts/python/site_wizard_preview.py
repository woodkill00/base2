#!/usr/bin/env python3
"""Operator-only, bounded Docker Compose launcher for generated local previews.

The caller must supply pre-built, digest-pinned images already in the local
engine. This tool never pulls, builds, contacts a provider, or runs in an API.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import http.client
import json
import os
import re
import secrets
import shutil
import ssl
import stat
import subprocess
import time
import sys
import uuid
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.python.site_wizard_runner import COMMIT, WizardError, _private_directory

IMAGE = re.compile(r"[a-z0-9][a-z0-9/._:-]{1,245}@sha256:[a-f0-9]{64}")
LOCAL_TAG = re.compile(r"base2-wizard-[a-z]+:[a-f0-9]{32}")
IMAGE_ID = re.compile(r"sha256:[a-f0-9]{64}")
PROFILE = re.compile(r"[a-z][a-z0-9-]{2,62}")
IMAGE_ROLES = {"edge", "postgres", "redis", "django", "api", "web"}
DOCKER_SOCKET = Path("/var/run/docker.sock")
OWNER_LABEL = "dev.base2.preview.attempt"
DB_ROLES = ("WORKSPACE", "WORKSPACE_WORKER", "RUNTIME_WORKER", "API_RUNTIME",
            "DATA_RIGHTS_WORKER", "EMAIL_WORKER")
MAX_PILOT_SECONDS = 60 * 60


class PreviewError(ValueError):
    """Stable preview failure reason safe for the operator receipt."""


class PreviewCleanupError(PreviewError):
    """Startup failed and the private launch directory must be retained."""

    def __init__(self, startup: Exception, cleanup: Exception):
        super().__init__("local_preview_cleanup_pending")
        self.diagnostic = {"startup": safe_failure(startup), "cleanup": safe_failure(cleanup)}


def safe_failure(exc: BaseException) -> dict[str, Any]:
    if isinstance(exc, (EngineError, PreviewCleanupError)):
        return {"error_code": str(exc), "detail": exc.diagnostic}
    if isinstance(exc, PreviewError):
        return {"error_code": str(exc)}
    if isinstance(exc, OSError):
        return {"error_code": "local_preview_io_failed"}
    return {"error_code": "local_preview_unavailable"}


class EngineError(PreviewError):
    """Fixed operation, reason and optional service state; never raw process output."""

    def __init__(self, args: list[str], exc: Exception):
        super().__init__("local_compose_operation_failed")
        operation = "other"
        if args[:1] == ["compose"] and len(args) > 7 and args[7] in {"up", "down", "config", "port", "ps", "exec"}:
            operation = "compose_" + args[7]
        elif args[:1] and args[0] in {"version", "build", "pull", "ps", "network", "volume", "image"}:
            operation = args[0]
        reason = "process_error"
        self.diagnostic: dict[str, Any] = {"operation": operation, "reason": reason}
        if isinstance(exc, subprocess.TimeoutExpired):
            reason = "timeout"
        elif isinstance(exc, OSError):
            reason = "execution_unavailable"
        elif isinstance(exc, subprocess.CalledProcessError):
            message = (exc.stderr or "")[-16384:].lower()
            if "unhealthy" in message:
                reason = "unhealthy"
            elif "didn't complete successfully" in message or "exited (" in message:
                reason = "service_exit"
            elif "address already in use" in message or "port is already allocated" in message:
                reason = "port_collision"
            elif "no space left on device" in message:
                reason = "no_space"
            elif "no such image" in message or "not found" in message and "manifest" in message:
                reason = "missing_image"
            self.diagnostic["exit_code"] = exc.returncode
        self.diagnostic["reason"] = reason


def project_name(attempt: str) -> str:
    try:
        parsed = uuid.UUID(attempt)
    except (AttributeError, TypeError, ValueError) as exc:
        raise PreviewError("invalid_attempt") from exc
    if str(parsed) != attempt:
        raise PreviewError("invalid_attempt")
    return f"base2w-{parsed.hex}"


def _roles() -> dict[str, str]:
    return {name: value for role in DB_ROLES
            for name, value in ((f"{role}_DB_USER", role.lower()),
                                (f"{role}_DB_PASSWORD", secrets.token_urlsafe(36)))}


def _image_refs(images: dict[str, Any], project: str) -> dict[str, str]:
    if not isinstance(images, dict) or set(images) != IMAGE_ROLES:
        raise PreviewError("invalid_local_preview_images")
    refs = {}
    for role, item in images.items():
        if isinstance(item, str) and IMAGE.fullmatch(item):
            refs[role] = item
        elif (role in {"api", "django", "web"} and isinstance(item, dict)
              and set(item) == {"ref", "id"}
              and isinstance(item["ref"], str) and LOCAL_TAG.fullmatch(item["ref"])
              and item["ref"] == f"base2-wizard-{role}:{project.removeprefix('base2w-')}"
              and isinstance(item["id"], str) and IMAGE_ID.fullmatch(item["id"])):
            refs[role] = item["ref"]
        else:
            raise PreviewError("invalid_local_preview_images")
    return refs


# Only the checked-in runtime catalogs and contract previously mounted in the
# API are staged. Keep them separate from secrets and all other child files.
API_INPUTS = (
    ("shared/config", "api-config", "/app/shared/config", (
        "archetypes-v1.json", "assurance-orchestrator-v1.json",
        "content-workspace-presets.generated.json", "credential-inventory-v1.json",
        "data-readiness-v1.json", "design-system-v1.json", "edge-readiness-v1.json",
        "identity-realms.json", "migration-compatibility-v1.json", "module-catalog.json",
        "operations-probes-v1.json", "optional-search-v1.json", "production-assurance-v1.json",
        "production-readiness-v1.json", "production-workflows-v1.json", "tenant-security.json",
    )),
    ("specs/001-django-fastapi-react/contracts", "api-contracts",
     "/app/specs/001-django-fastapi-react/contracts", ("openapi.yaml",)),
)
API_INPUT_LIMIT = 1024 * 1024


def _stage_api_inputs(site: Path, launch: Path) -> None:
    for relative, staged, _, names in API_INPUTS:
        source = site / relative
        if source.resolve() != source or not source.is_dir():
            raise PreviewError("preview_api_inputs_invalid")
        target = launch / staged
        target.mkdir(mode=0o700)
        for name in names:
            path = source / name
            try:
                # Refuse nonregular files before reading; nonblocking open also
                # prevents waiting on a FIFO while checking the actual handle.
                with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as file:
                    info = os.fstat(file.fileno())
                    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > API_INPUT_LIMIT:
                        raise PreviewError("preview_api_inputs_invalid")
                    content = file.read(API_INPUT_LIMIT + 1)
                if len(content) > API_INPUT_LIMIT:
                    raise PreviewError("preview_api_inputs_invalid")
            except OSError as exc:
                raise PreviewError("preview_api_inputs_invalid") from exc
            with (target / name).open("xb") as output:
                output.write(content)
                os.fchmod(output.fileno(), 0o644)
        # Docker mounts this directory, not the private launch parent. The API
        # runs as a different UID and needs traversal; the host parent stays 0700.
        target.chmod(0o755)


def render_compose(attempt: str, site_profile: str, images: dict[str, Any], *,
                   launch: Path) -> dict[str, Any]:
    """Pure fixed topology, with no host-control mounts or host-facing app API."""
    project = project_name(attempt)
    if (not isinstance(site_profile, str) or not PROFILE.fullmatch(site_profile)
            or not launch.is_absolute()):
        raise PreviewError("invalid_local_preview_configuration")
    images = _image_refs(images, project)
    owner = {OWNER_LABEL: attempt}
    local = {"labels": owner, "networks": ["private"], "pull_policy": "never",
             "restart": "no", "security_opt": ["no-new-privileges:true"]}
    bounded = {**local, "cap_drop": ["ALL"]}
    db = {"POSTGRES_USER": "base2_owner", "POSTGRES_PASSWORD": secrets.token_urlsafe(36),
          "POSTGRES_DB": "base2_preview"}
    roles = _roles()
    db_base = {"DB_HOST": "postgres", "DB_PORT": "5432", "DB_NAME": db["POSTGRES_DB"],
               "DB_SSLMODE": "disable", "SITE_PROFILE": site_profile}
    private_api = {
        **db_base, "ENV": "development", "PROJECT_NAME": project, "PORT": "5001",
        "API_WORKERS": "1", "BASE2_PROCESS_ROLE": "api", "API_DOCS_ENABLED": "false",
        "DB_USER": roles["API_RUNTIME_DB_USER"], "DB_PASSWORD": roles["API_RUNTIME_DB_PASSWORD"],
        "WORKSPACE_DB_USER": roles["WORKSPACE_DB_USER"],
        "WORKSPACE_DB_PASSWORD": roles["WORKSPACE_DB_PASSWORD"],
        "SESSION_COOKIE_NAME": f"{project}_session", "CSRF_COOKIE_NAME": f"{project}_csrf",
        "COOKIE_SECURE": "true", "COOKIE_SAMESITE": "Lax",
        "JWT_SECRET": secrets.token_urlsafe(48), "TOKEN_PEPPER": secrets.token_urlsafe(48),
        "IDENTITY_ENCRYPTION_KEY": base64.urlsafe_b64encode(secrets.token_bytes(32)).decode(),
        "GOOGLE_OAUTH_ENABLED": "false", "OPERATIONS_ALERTS_ENABLED": "false",
        "CONTENT_WORKSPACE_STORAGE_BACKEND": "local", "BASE2_EMAIL_ADAPTER": "disabled",
        "CELERY_BROKER_URL": "redis://redis:6379/0", "DJANGO_INTERNAL_BASE_URL": "http://django:8000",
    }
    postgres_ready = {"postgres": {"condition": "service_healthy"}}
    roles_ready = {"roles": {"condition": "service_completed_successfully"}}
    schema_ready = {"api-schema": {"condition": "service_completed_successfully"}}
    services = {
        "postgres": {**local, "image": images["postgres"], "environment": db,
                     "volumes": ["pgdata:/var/lib/postgresql/data"],
                     # The image initializes a temporary socket-only server; callers require TCP.
                     "healthcheck": {"test": ["CMD", "pg_isready", "-h", "127.0.0.1",
                                              "-U", db["POSTGRES_USER"], "-d", db["POSTGRES_DB"]],
                                     "interval": "3s", "timeout": "2s", "retries": 20}},
        "roles": {**bounded, "image": images["postgres"], "depends_on": postgres_ready,
                  "environment": {**db, **roles, "DB_HOST": "postgres"},
                  "volumes": ["../site/postgres/bootstrap-workspace-role.sh:/bootstrap:ro"],
                  "entrypoint": ["/bin/sh", "/bootstrap"]},
        "api-schema": {**bounded, "image": images["api"], "depends_on": roles_ready,
                       "environment": {**db_base, "ENV": "development",
                                       "BASE2_PROCESS_ROLE": "migration",
                                       "DB_USER": db["POSTGRES_USER"], "DB_PASSWORD": db["POSTGRES_PASSWORD"],
                                       "API_MIGRATIONS_ENABLED": "true"},
                       "command": ["python", "-m", "api.scripts.migrate"]},
        "django": {**bounded, "image": images["django"], "depends_on": {**roles_ready, **schema_ready},
                   "environment": {**db_base, **{k: v for k, v in roles.items() if k.endswith("_USER")},
                                   "DJANGO_SECRET_KEY": secrets.token_urlsafe(48),
                                   "DB_USER": db["POSTGRES_USER"], "DB_PASSWORD": db["POSTGRES_PASSWORD"],
                                   "DJANGO_ALLOWED_HOSTS": "django,127.0.0.1", "DJANGO_DEBUG": "false"},
                   "healthcheck": {"test": ["CMD", "python", "-c",
                                            "import socket; socket.create_connection(('127.0.0.1',8000),2).close()"],
                                   "interval": "3s", "timeout": "3s", "retries": 30}},
        "redis": {**local, "image": images["redis"], "command": ["redis-server", "--save", "", "--appendonly", "no"]},
        "api": {**bounded, "image": images["api"], "environment": private_api,
                "depends_on": {"django": {"condition": "service_healthy"}, **schema_ready,
                               "redis": {"condition": "service_started"}},
                "volumes": [*(f"./{staged}:{target}:ro" for _, staged, target, _ in API_INPUTS),
                            "workspace:/var/lib/base2/content-workspace"]},
        "web": {**local, "image": images["web"], "depends_on": {"api": {"condition": "service_started"}}},
        "edge": {**local, "image": images["edge"], "networks": ["private", "ingress"],
                 "depends_on": {"web": {"condition": "service_started"}},
                 "ports": [{"target": 8443, "host_ip": "127.0.0.1", "protocol": "tcp", "published": "0"}],
                 "command": ["/bin/sh", "-c",
                             f"exec timeout -k 10s {MAX_PILOT_SECONDS}s nginx -g 'daemon off;'"],
                 "volumes": ["./edge.conf:/etc/nginx/conf.d/default.conf:ro",
                             "./edge.crt:/etc/base2-preview/edge.crt:ro",
                             "./edge.key:/etc/base2-preview/edge.key:ro",
                             "./edge.auth:/etc/base2-preview/edge.auth:ro"]},
    }
    return {"name": project, "services": services,
            "networks": {
                "private": {"driver": "bridge", "internal": True, "labels": owner},
                # Only the fixed-function TLS proxy attaches to the port-publishing
                # network. Suppress direct-routing mode; backing services stay private.
                "ingress": {"driver": "bridge", "labels": owner, "driver_opts": {
                    "com.docker.network.bridge.gateway_mode_ipv4": "nat",
                }},
            },
            "volumes": {name: {"labels": owner} for name in ("pgdata", "workspace")}}


def render_edge(site_profile: str) -> str:
    if not isinstance(site_profile, str) or not PROFILE.fullmatch(site_profile):
        raise PreviewError("invalid_profile")
    return f"""server {{
    listen 8443 ssl;
    server_name 127.0.0.1;
    ssl_certificate /etc/base2-preview/edge.crt;
    ssl_certificate_key /etc/base2-preview/edge.key;
    ssl_protocols TLSv1.2 TLSv1.3;
    auth_basic "Base2 local preview";
    auth_basic_user_file /etc/base2-preview/edge.auth;
    if ($host != "127.0.0.1") {{ return 421; }}
    access_log off;
    add_header Cache-Control "no-store" always;
    add_header X-Robots-Tag "noindex, nofollow" always;
    proxy_set_header Authorization "";
    proxy_set_header X-Tenant-Id {site_profile};
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-Proto https;
    proxy_set_header X-Forwarded-For $remote_addr;
    proxy_hide_header Cache-Control;
    location = /api/health {{ proxy_pass http://api:5001; }}
    location = /api/forms/contact {{ proxy_pass http://api:5001; }}
    location = /api/content {{ proxy_pass http://api:5001; }}
    location ~ "^/api/content/[a-z][a-z0-9-]{{0,159}}/[a-z][a-z0-9-]{{0,159}}$" {{
        proxy_pass http://api:5001;
    }}
    location /api/ {{ return 404; }}
    location / {{ proxy_pass http://web:8080; }}
}}
"""


def verified_child(state: Path, attempt: str, source_commit: str) -> tuple[Path, str]:
    project_name(attempt)
    _private_directory(state)
    attempt_root = state / attempt
    _private_directory(attempt_root)
    site = attempt_root / "site"
    try:
        receipt = json.loads((attempt_root / "receipt.json").read_text(encoding="utf8"))
        profile = json.loads((site / "site-wizard-brand.json").read_text(encoding="utf8"))
        identifier = profile["runtime_profile"]
        if not PROFILE.fullmatch(identifier):
            raise PreviewError("invalid_generated_profile")
        data = json.loads((site / "site_profiles" / f"{identifier}.json").read_text(encoding="utf8"))
        digest = hashlib.sha256(
            json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
        ).hexdigest()
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise PreviewError("generated_child_unavailable") from exc
    if (not isinstance(source_commit, str) or not COMMIT.fullmatch(source_commit) or site.is_symlink()
            or receipt.get("source_commit") != source_commit or receipt.get("attempt_id") != attempt
            or receipt.get("child_id") != f"base2-child-{identifier}" or receipt.get("status") != "generated"
            or profile.get("runtime_profile_digest") != digest or data.get("siteId") != identifier):
        raise PreviewError("generated_child_unavailable")
    return attempt_root, identifier


class LocalEngine:
    """Explicit local Unix socket only; statically bound command executable."""
    def __init__(self) -> None:
        executable = shutil.which("docker")
        if not executable or not DOCKER_SOCKET.exists() or not stat.S_ISSOCK(DOCKER_SOCKET.stat().st_mode):
            raise PreviewError("local_docker_unavailable")
        self.base = [executable, "--host", f"unix://{DOCKER_SOCKET}"]
        self.env = {"PATH": os.defpath, "HOME": str(Path.home()),
                    "COMPOSE_DISABLE_ENV_FILE": "true", "DOCKER_CLI_HINTS": "false"}
        # The older Docker localhost publication behavior is not accepted for
        # private previews (see the official Docker port-publishing warning).
        version = self.run(["version", "--format", "{{.Server.Version}}"])
        match = re.match(r"^(\d+)\.\d+\.\d+", version)
        if not match or int(match[1]) < 28:
            raise PreviewError("local_docker_version_not_supported")

    def run(self, args: list[str], *, timeout: int = 10) -> str:
        try:
            result = subprocess.run(
                self.base + args, timeout=timeout, check=True, capture_output=True,
                text=True, env=self.env,
            )
            return result.stdout.strip()
        except (OSError, subprocess.SubprocessError) as exc:
            raise EngineError(args, exc) from exc


def _compose(launch: Path, project: str) -> list[str]:
    return ["compose", "--env-file", "/dev/null", "--file", str(launch / "compose.json"),
            "--project-name", project]


def _objects(engine: LocalEngine, project: str, attempt: str, *, empty: bool = False) -> None:
    """Never remove an object without the Compose project and our own exact ownership label."""
    for args in (["ps", "-aq"], ["network", "ls", "-q"], ["volume", "ls", "-q"]):
        selection = f"label=com.docker.compose.project={project}"
        paths = engine.run([*args, "--filter", selection])
        owned = engine.run([*args, "--filter", selection, "--filter", f"label={OWNER_LABEL}={attempt}"])
        if set(paths.splitlines()) != set(owned.splitlines()) or (empty and paths):
            raise PreviewError("preview_project_collision")


def _service_states(engine: LocalEngine, launch: Path, project: str, attempt: str) -> list[dict]:
    """Best-effort snapshot of only the trusted fixed topology, before teardown."""
    services = {"postgres", "roles", "api-schema", "django", "redis", "api", "web", "edge"}
    states = {"created", "running", "exited", "restarting", "paused", "dead", "removing"}
    health_values = {"starting", "healthy", "unhealthy"}
    try:
        _objects(engine, project, attempt)
        raw = engine.run([*_compose(launch, project), "ps", "--all", "--format", "json"])
        if len(raw) > 64 * 1024 or not raw.strip():
            return []
        rows = json.loads(raw) if raw.lstrip().startswith("[") else [json.loads(line) for line in raw.splitlines()]
        safe = {}
        for row in rows[:32]:
            if not isinstance(row, dict):
                continue
            service, state = row.get("Service"), row.get("State")
            if not isinstance(service, str) or service not in services or not isinstance(state, str) or state not in states:
                continue
            item: dict[str, Any] = {"service": service, "state": state}
            health, code = row.get("Health"), row.get("ExitCode")
            if isinstance(health, str) and health in health_values:
                item["health"] = health
            if type(code) is int and 0 <= code <= 255:
                item["exit_code"] = code
            safe[service] = item
        return [safe[key] for key in sorted(safe)]
    except (OSError, ValueError):
        return []


def _matches_repo_digest(info: dict, ref: str) -> bool:
    names = info.get("RepoDigests") or []
    if ref in names:
        return True
    # Docker may render official Docker Hub image names in either form.
    return bool(re.fullmatch(r"[a-z][a-z0-9_-]*@sha256:[a-f0-9]{64}", ref)
                and "docker.io/library/" + ref in names)


def _validate_images(engine: LocalEngine, images: dict[str, Any], *, commit: str,
                     profile: str, project: str) -> None:
    for role, image in sorted(_image_refs(images, project).items()):
        try:
            obj, = json.loads(engine.run(["image", "inspect", image]))
            metadata = obj["Config"].get("Labels") or {}
        except (KeyError, TypeError, ValueError) as exc:
            raise PreviewError("local_image_identity_invalid") from exc
        requested = images[role]
        if isinstance(requested, str):
            matches = _matches_repo_digest(obj, image)
        else:
            matches = requested["id"] == obj.get("Id") and image in (obj.get("RepoTags") or [])
        if not matches:
            raise PreviewError("local_image_digest_mismatch")
        if role == "postgres" and "PG_MAJOR=16" not in (obj["Config"].get("Env") or []):
            raise PreviewError("local_postgres_major_mismatch")
        if role in {"web", "api", "django"} and (
                metadata.get("org.opencontainers.image.revision") != commit
                or metadata.get("dev.base2.preview.profile") != profile):
            raise PreviewError("local_image_profile_mismatch")
        if role == "edge" and not image.split("@")[0].endswith(("nginx", "nginx-alpine")):
            raise PreviewError("preview_edge_image_wrong_runtime")
        if role == "web" and metadata.get("dev.base2.preview.csrf") != f"{project}_csrf":
            raise PreviewError("local_image_csrf_mismatch")


def _private_write(path: Path, content: str, mode: int = 0o600) -> None:
    with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w", encoding="utf8") as f:
        f.write(content)
        # The launch directory stays private. Only explicit configurations
        # such as the mounted htpasswd hash need a readable in-container mode.
        os.fchmod(f.fileno(), mode)


def _tls_and_auth(launch: Path, password: str) -> None:
    openssl = shutil.which("openssl")
    if not openssl:
        raise PreviewError("local_tls_tool_unavailable")
    try:
        subprocess.run([openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                        "-subj", "/CN=127.0.0.1", "-addext", "subjectAltName=IP:127.0.0.1",
                        "-days", "1", "-out", str(launch / "edge.crt"),
                        "-keyout", str(launch / "edge.key")],
                       check=True, timeout=15, capture_output=True)
        result = subprocess.run([openssl, "passwd", "-apr1", "-stdin"], check=True,
                                timeout=5, capture_output=True, input=(password + "\n").encode())
    except (OSError, subprocess.SubprocessError) as exc:
        raise PreviewError("local_tls_setup_failed") from exc
    _private_write(launch / "edge.auth", "owner:" + result.stdout.decode().strip() + "\n", 0o644)
    _private_write(launch / "owner-password.txt", password + "\n")


def _check_edge(port: int, launch: Path, password: str, profile: str) -> None:
    context = ssl.create_default_context(cafile=str(launch / "edge.crt"))
    expected = f'data-site-id="{profile}"'.encode()
    encoded = base64.b64encode(f"owner:{password}".encode()).decode()
    try:
        for path, headers, code in (("/", {}, 401),
                                    ("/api/health", {}, 401),
                                    ("/", {"Authorization": f"Basic {encoded}"}, 200),
                                    ("/api/health", {"Authorization": f"Basic {encoded}"}, 200)):
            conn = http.client.HTTPSConnection("127.0.0.1", port, context=context, timeout=5)
            try:
                conn.request("GET", path, headers=headers)
                response = conn.getresponse()
                if response.status != code:
                    raise PreviewError("preview_edge_acceptance_failed")
                body = response.read(250001)
                if code == 200 and path == "/" and (len(body) > 250000 or expected not in body):
                    raise PreviewError("preview_profile_binding_failed")
            finally:
                conn.close()
    except (http.client.HTTPException, OSError) as exc:
        raise PreviewError("preview_edge_acceptance_failed") from exc


def _down(engine: LocalEngine, launch: Path, project: str, attempt: str) -> None:
    _objects(engine, project, attempt)
    engine.run([*_compose(launch, project), "down", "--volumes", "--timeout", "8"], timeout=30)
    _objects(engine, project, attempt, empty=True)


def start(*, state: Path, attempt: str, source_commit: str, images: dict[str, Any],
          engine: LocalEngine | None = None) -> dict[str, Any]:
    root, profile = verified_child(state, attempt, source_commit)
    launch = root / "preview"
    project = project_name(attempt)
    command = _compose(launch, project)
    topology = render_compose(attempt, profile, images, launch=launch)
    engine = engine or LocalEngine()
    _objects(engine, project, attempt, empty=True)
    _validate_images(engine, images, commit=source_commit, profile=profile, project=project)
    # Exclusive local reservation: another start cannot claim the same attempt.
    try:
        launch.mkdir(mode=0o700)
    except OSError as exc:
        raise PreviewError("preview_reservation_failed") from exc
    password = secrets.token_urlsafe(36)
    try:
        _private_write(launch / "compose.json", json.dumps(topology, sort_keys=True))
        _private_write(launch / "edge.conf", render_edge(profile), 0o644)
        _tls_and_auth(launch, password)
        _stage_api_inputs(root / "site", launch)
        engine.run([*command, "config", "--quiet"])
    except (PreviewError, OSError, KeyboardInterrupt):
        # No docker resources have been created; discard only the new reservation.
        shutil.rmtree(launch)
        raise
    try:
        engine.run([*command, "up", "--no-build", "--pull", "never", "-d",
                    "--wait", "--wait-timeout", "110"], timeout=120)
        endpoint = engine.run([*command, "port", "edge", "8443"])
        if not re.fullmatch(r"127\.0\.0\.1:[1-9][0-9]{0,4}", endpoint):
            raise PreviewError("preview_binding_unverified")
        port = int(endpoint.rsplit(":", 1)[1])
        if port > 65535:
            raise PreviewError("preview_binding_unverified")
        _check_edge(port, launch, password, profile)
    except (PreviewError, OSError, KeyboardInterrupt) as exc:
        if isinstance(exc, EngineError):
            exc.diagnostic["services"] = _service_states(engine, launch, project, attempt)
        try:
            _down(engine, launch, project, attempt)
            shutil.rmtree(launch)
        except (PreviewError, OSError) as cleanup:
            if isinstance(exc, KeyboardInterrupt):
                raise exc from cleanup
            raise PreviewCleanupError(exc, cleanup) from exc
        raise
    return {"status": "started_unverified_pilot", "attempt_id": attempt,
            "profile_id": profile, "url": f"https://127.0.0.1:{port}/"}


def stop(*, state: Path, attempt: str, source_commit: str,
         engine: LocalEngine | None = None) -> dict[str, str]:
    project = project_name(attempt)
    if not isinstance(source_commit, str) or not COMMIT.fullmatch(source_commit):
        raise PreviewError("invalid_source_commit")
    _private_directory(state)
    root = state / attempt
    _private_directory(root)
    launch = root / "preview"
    _private_directory(launch)
    if not (launch / "compose.json").is_file() or (launch / "compose.json").is_symlink():
        raise PreviewError("preview_configuration_unavailable")
    _down(engine or LocalEngine(), launch, project, attempt)
    shutil.rmtree(launch)
    return {"status": "stopped", "attempt_id": attempt}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("start", "stop"))
    parser.add_argument("attempt")
    args = parser.parse_args()
    try:
        directory = os.environ.get("BASE2_WIZARD_STATE_ROOT")
        commit = os.environ.get("BASE2_WIZARD_SOURCE_COMMIT")
        if not directory or not commit:
            raise PreviewError("local_runner_not_configured")
        kwargs = {"state": Path(directory), "source_commit": commit, "attempt": args.attempt}
        if args.operation == "start":
            raw = sys.stdin.buffer.read(4097)
            if len(raw) > 4096:
                raise PreviewError("preview_configuration_too_large")
            outcome = start(**kwargs, images=json.loads(raw))
            print(json.dumps(outcome, sort_keys=True), flush=True)
            # Keep the host operator in control. Timeout or Ctrl+C tears down
            # only this run. The edge also expires internally if hard-killed.
            try:
                time.sleep(MAX_PILOT_SECONDS)
            except KeyboardInterrupt:
                pass
            print(json.dumps(stop(**kwargs), sort_keys=True), flush=True)
        else:
            print(json.dumps(stop(**kwargs), sort_keys=True), flush=True)
        return 0
    except KeyboardInterrupt:
        print(json.dumps({"error_code": "local_preview_interrupted"}), flush=True)
        return 130
    except ValueError as exc:
        code = str(exc) if isinstance(exc, (PreviewError, WizardError)) else "invalid_local_preview_configuration"
        print(json.dumps({"error_code": code}), flush=True)
        return 2
    except OSError:
        print(json.dumps({"error_code": "local_preview_io_failed"}), flush=True)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
