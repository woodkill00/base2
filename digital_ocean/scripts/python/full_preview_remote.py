#!/usr/bin/env python3
"""Fixed-argv, credential-safe SSH bootstrap for the complete preview stack."""
from __future__ import annotations

import hashlib
import ipaddress
import json
import re
import shlex
import stat
import subprocess
import sys
import time
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path

from digital_ocean.scripts.python.full_preview_policy import DEFAULT_PROFILE, SITE_PROFILES, validate_owner_cidrs
from digital_ocean.scripts.python.live_preview_provider import LivePreviewConfig
from digital_ocean.scripts.python.preview_build_evidence import Evidence, run_bootstrap
from digital_ocean.scripts.python.preview_run_events import run_key


class FullPreviewRemoteError(RuntimeError):
    def __init__(self, message, *, stage="unknown", reason="remote-failure", exit_code=None,
                 warmup_cause="unknown"):
        super().__init__(message)
        self.stage = stage if stage in BOOTSTRAP_STAGES | TRANSPORT_STAGES else "unknown"
        self.reason = reason if reason in {"remote-failure", "timeout", "nonzero-exit"} else "remote-failure"
        self.exit_code = exit_code if type(exit_code) is int and -255 <= exit_code <= 255 else None
        self.warmup_cause = (
            warmup_cause if self.stage == "clamav-warmup" and
            isinstance(warmup_cause, str) and warmup_cause in WARMUP_CAUSES else "unknown"
        )


BOOTSTRAP_STAGES = frozenset("argument-validation host-prerequisites private-inputs cloud-init-wait docker-install docker-start swap-admission env-render media-inspector-attestation acme-bootstrap compose-build clamav-warmup migration-dependencies database-role-bootstrap api-migrations django-migrations preview-lifecycle-bootstrap compose-up media-inspector-identity service-inventory service-health application-owner traefik-policy receipt".split())
TRANSPORT_STAGES = frozenset({"ssh-readiness", "source-transfer", "private-input-transfer", "bootstrap-receipt"})
STAGE_MARKER = re.compile(r"full-preview-stage(?:-failed)?:([a-z-]+)(?: exit=([0-9]{1,3}))?")
WARMUP_CAUSES = frozenset({"oom", "exited", "unhealthy", "deadline"})


def failure_warmup_cause(stdout: str, stderr: str) -> str:
    values = [
        line.strip().removeprefix("full-preview-warmup-cause:")
        for line in (stdout + "\n" + stderr).splitlines()
        if line.strip().startswith("full-preview-warmup-cause:")
    ]
    return values[0] if len(values) == 1 and values[0] in WARMUP_CAUSES else "unknown"


def failure_stage(stdout: str, stderr: str) -> str:
    stages = []
    for line in (stdout + "\n" + stderr).splitlines():
        match = STAGE_MARKER.fullmatch(line.strip())
        if match and match[1] in BOOTSTRAP_STAGES:
            stages.append(match[1])
    return stages[-1] if stages else "unknown"


SENSITIVE_LINE = re.compile(
    r"(?i)(password|passwd|secret|token|authorization|credential|private[_ -]?key|htpasswd)"
)
TOKEN_SHAPE = re.compile(r"(?<![A-Za-z0-9])[A-Za-z0-9_./+=-]{32,}(?![A-Za-z0-9])")
SOURCE_TRANSFER_TIMEOUT_SECONDS = 900
PRIVATE_TRANSFER_TIMEOUT_SECONDS = 180
REMOTE_BOOTSTRAP_TIMEOUT_SECONDS = 2700


def _timeout_text(value: object) -> str:
    """Normalize TimeoutExpired streams for safe diagnostic processing."""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value if isinstance(value, str) else ""


def safe_diagnostic(stdout: str, stderr: str) -> str:
    """Return a bounded, line-filtered build diagnostic safe for operator evidence."""
    retained = []
    stage_markers = []
    # Process stdout first so terminal stderr remains inside the bounded tail.
    # Stage markers are retained separately below regardless of stream volume.
    for raw in (stdout + "\n" + stderr).splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("full-preview-stage:") or line.startswith("full-preview-stage-failed:"):
            match = STAGE_MARKER.fullmatch(line)
            if match and match[1] in BOOTSTRAP_STAGES:
                stage_markers.append(line)
            continue
        if SENSITIVE_LINE.search(line):
            retained.append("[redacted sensitive diagnostic line]")
            continue
        retained.append(TOKEN_SHAPE.sub("[redacted-token]", line))
    selected = retained[-11:] + stage_markers[-1:]
    return " | ".join(selected)[:2000] or "no safe remote diagnostic"

class FullPreviewSshBootstrap:
    def __init__(self, *, known_hosts: Path, owner_cidr: str, operator_auth: Path, flower_auth: Path,
                 django_username: Path, django_email: Path, django_password: Path,
                 pgadmin_email: Path, pgadmin_password: Path,
                 runner: Callable = subprocess.run, sleep=time.sleep, attempts: int = 60,
                 application_owner: Path | None = None, preview_mode: str = 'full',
                 mail_trial: Path | None = None, google_client_id: Path | None = None):
        if preview_mode not in {'full', 'restricted'}:
            raise FullPreviewRemoteError('invalid preview mode')
        self.preview_mode = preview_mode
        self.application_owner = application_owner
        self.mail_trial = mail_trial
        self.google_client_id = google_client_id
        self.known_hosts = known_hosts
        self.owner_cidr = validate_owner_cidrs([owner_cidr])[0]
        self.operator_auth = operator_auth
        self.flower_auth = flower_auth
        self.application_inputs = (
            (django_username, "/run/base2-django.username"),
            (django_email, "/run/base2-django.email"),
            (django_password, "/run/base2-django.password"),
            (pgadmin_email, "/run/base2-pgadmin.email"),
            (pgadmin_password, "/run/base2-pgadmin.password"),
        )
        self.runner = runner
        if application_owner is not None:
            if (not application_owner.is_file() or application_owner.is_symlink()
                    or stat.S_IMODE(application_owner.stat().st_mode) & 0o077):
                raise FullPreviewRemoteError("application owner must be an owner-only real file")
            self.application_inputs += ((application_owner, "/run/base2-owner.json"),)
        self.sleep = sleep
        self.attempts = attempts
        if not 1 <= attempts <= 60:
            raise FullPreviewRemoteError("SSH attempts exceed bounded policy")
        for label, path in (
            ("operator auth", operator_auth), ("Flower auth", flower_auth),
            ("Django username", django_username), ("Django email", django_email),
            ("Django password", django_password), ("pgAdmin email", pgadmin_email),
            ("pgAdmin password", pgadmin_password),
        ):
            if not path.is_file() or path.is_symlink() or stat.S_IMODE(path.stat().st_mode) & 0o077:
                raise FullPreviewRemoteError(f"{label} must be an owner-only real file")

    def _run(self, argv, **kwargs):
        return self.runner(argv, text=True, capture_output=True, check=False, **kwargs)

    def _options(self, config):
        return ["-i", str(config.ssh_private_key), "-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes",
                "-o", "StrictHostKeyChecking=accept-new", "-o", f"UserKnownHostsFile={self.known_hosts}",
                "-o", "ConnectTimeout=5"]

    def deploy(self, ip_address: str, config: LivePreviewConfig) -> None:
        address = str(ipaddress.IPv4Address(ip_address))
        config.validate()
        if config.site_profile not in SITE_PROFILES:
            raise FullPreviewRemoteError("unknown preview site profile")
        if config.profile_digest is not None and not re.fullmatch(r"[0-9a-f]{64}", config.profile_digest):
            raise FullPreviewRemoteError("invalid preview profile digest")
        if config.site_profile != DEFAULT_PROFILE and (
            config.profile_digest is None or self.application_owner is not None
        ):
            raise FullPreviewRemoteError("invalid profile binding for bootstrap")
        if self.mail_trial is not None:
            from digital_ocean.scripts.python.mail_trial_config import load_trial
            load_trial(self.mail_trial, config.zone)
        if self.google_client_id is not None:
            from digital_ocean.scripts.python.google_preview_config import read_client_id
            read_client_id(self.google_client_id)
        with config.source_archive.open("rb") as stream:
            archive_digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if archive_digest != config.archive_sha256:
            raise FullPreviewRemoteError("source archive digest mismatch")
        self.known_hosts.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.known_hosts.touch(mode=0o600, exist_ok=True)
        self.known_hosts.chmod(0o600)
        options = self._options(config)
        target = f"root@{address}"
        for attempt in range(self.attempts):
            try:
                ready = self._run(["ssh", *options, target, "true"], timeout=15)
            except subprocess.TimeoutExpired as exc:
                raise FullPreviewRemoteError("bounded SSH readiness timed out", stage="ssh-readiness", reason="timeout") from exc
            if ready.returncode == 0:
                break
            if attempt + 1 == self.attempts:
                raise FullPreviewRemoteError("bounded SSH wait exhausted", stage="ssh-readiness", reason="nonzero-exit", exit_code=ready.returncode)
            self.sleep(5)
        unmanaged = "test ! -e /etc/preview-evidence/managed && test ! -L /etc/preview-evidence/managed"
        try:
            ownership = self._run(["ssh", *options, target, unmanaged], timeout=15)
        except subprocess.TimeoutExpired as exc:
            raise FullPreviewRemoteError("preview ownership check timed out", stage="ssh-readiness", reason="timeout") from exc
        if ownership.returncode != 0:
            raise FullPreviewRemoteError("direct preview mutation denied", stage="ssh-readiness", reason="nonzero-exit")
        copies = (
            (config.source_archive, "/tmp/base2-full-preview-source.tar"),
            (self.operator_auth, "/run/base2-operator.htpasswd"),
            (self.flower_auth, "/run/base2-flower.htpasswd"),
            *self.application_inputs,
        )
        if self.mail_trial is not None:
            copies += ((self.mail_trial, '/run/base2-mail-trial.json'),)
        if self.google_client_id is not None:
            copies += ((self.google_client_id, '/run/base2-google-client-id'),)
        for source, destination in copies:
            stage = "source-transfer" if source == config.source_archive else "private-input-transfer"
            timeout = (
                SOURCE_TRANSFER_TIMEOUT_SECONDS
                if source == config.source_archive
                else PRIVATE_TRANSFER_TIMEOUT_SECONDS
            )
            try:
                result = self._run(
                    ["scp", *options, str(source), f"{target}:{destination}"],
                    timeout=timeout,
                )
            except subprocess.TimeoutExpired as exc:
                raise FullPreviewRemoteError("bounded private preview transfer timed out", stage=stage, reason="timeout") from exc
            if result.returncode != 0:
                raise FullPreviewRemoteError("private preview transfer failed", stage=stage, reason="nonzero-exit", exit_code=result.returncode)
        command = (
            "set -euo pipefail; "
            "exec 9>>/run/base2-preview-mutation.lock; flock -n 9 || exit 75; "
            f"{{ {unmanaged}; }} || exit 75; "
            f"printf '%s  %s\\n' '{config.archive_sha256}' /tmp/base2-full-preview-source.tar | sha256sum -c - >/dev/null; "
            "rm -rf -- /opt/base2-full-preview; install -d -m 0755 /opt/base2-full-preview; "
            "tar -xf /tmp/base2-full-preview-source.tar -C /opt/base2-full-preview --no-same-owner; "
            "exec bash /opt/base2-full-preview/digital_ocean/scripts/bash/full-preview-remote.sh "
            f"'{config.zone}' '{config.droplet_name}' '{config.source_commit}' '{config.archive_sha256}' '{self.owner_cidr}'"
        )
        if config.profile_digest is not None:
            command += f" '{self.preview_mode}' '{config.site_profile}' '{config.profile_digest}'"
        elif self.preview_mode == 'restricted':
            command += " 'restricted'"
        try:
            argv = ["ssh", *options, target, "bash", "-lc", shlex.quote(command)]
            if self.runner is subprocess.run:
                evidence = Evidence(config.source_commit, config.archive_sha256, BOOTSTRAP_STAGES, run_key(config.admission_tag) if config.admission_tag else config.plan_digest)
                argv[-1] = shlex.quote("export BUILDKIT_PROGRESS=plain COMPOSE_PROGRESS=plain; " + command)
                try:
                    deployed = run_bootstrap(argv, REMOTE_BOOTSTRAP_TIMEOUT_SECONDS, evidence)
                finally:
                    # Reporting must never mask deployment or interrupt cleanup.
                    with suppress(Exception):
                        print(evidence.report(), file=sys.stderr)
            else:
                deployed = self._run(argv, timeout=REMOTE_BOOTSTRAP_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired as exc:
            diagnostic = safe_diagnostic(
                _timeout_text(exc.stdout),
                _timeout_text(exc.stderr),
            )
            raise FullPreviewRemoteError(
                f"bounded full preview bootstrap timed out: {diagnostic}",
                stage=failure_stage(_timeout_text(exc.stdout), _timeout_text(exc.stderr)),
                reason="timeout",
                warmup_cause=failure_warmup_cause(_timeout_text(exc.stdout), _timeout_text(exc.stderr)),
            ) from exc
        if deployed.returncode != 0:
            diagnostic = safe_diagnostic(deployed.stdout, deployed.stderr)
            raise FullPreviewRemoteError(
                f"full preview bootstrap failed (exit={deployed.returncode}): {diagnostic}",
                stage=failure_stage(deployed.stdout, deployed.stderr),
                reason="nonzero-exit", exit_code=deployed.returncode,
                warmup_cause=failure_warmup_cause(deployed.stdout, deployed.stderr),
            )
        try:
            receipt = json.loads([line for line in deployed.stdout.splitlines() if line.strip()][-1])
        except (IndexError, json.JSONDecodeError) as exc:
            raise FullPreviewRemoteError("bootstrap receipt is malformed", stage="bootstrap-receipt") from exc
        if not isinstance(receipt, dict) or receipt.get("ok") is not True or receipt.get("mode") != "full-preview" or receipt.get("secretValuesEmitted") != 0:
            raise FullPreviewRemoteError("bootstrap receipt failed validation", stage="bootstrap-receipt")
        if self.preview_mode == 'restricted' and receipt.get('previewMode') != 'restricted':
            raise FullPreviewRemoteError('restricted bootstrap receipt missing', stage="bootstrap-receipt")

        if config.profile_digest is not None and (
            receipt.get("profileId") != config.site_profile
            or receipt.get("profileDigest") != config.profile_digest
            or receipt.get("sourceCommit") != config.source_commit
            or receipt.get("sourceArchiveSha256") != config.archive_sha256
        ):
            raise FullPreviewRemoteError("bootstrap profile or source mismatch", stage="bootstrap-receipt")

    def health(self, ip_address: str, fqdn: str) -> bool:
        address = str(ipaddress.IPv4Address(ip_address))
        result = self._run(["curl", "-ksS", "-o", "/dev/null", "-w", "%{http_code}", "--max-time", "15",
                            "--resolve", f"{fqdn}:443:{address}", f"https://{fqdn}/api/health"], timeout=20)
        return result.returncode == 0 and result.stdout.strip() == "200"
