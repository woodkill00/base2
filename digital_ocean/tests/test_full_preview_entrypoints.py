from __future__ import annotations

import hashlib
import json
import shlex
import subprocess
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from digital_ocean.scripts.python import full_preview_cli, full_preview_expire, full_preview_live
from digital_ocean.scripts.python.full_preview_expire import ExpiryError, LeaseDigitalOceanProvider
from digital_ocean.scripts.python.full_preview_remote import (
    PRIVATE_TRANSFER_TIMEOUT_SECONDS,
    REMOTE_BOOTSTRAP_TIMEOUT_SECONDS,
    SOURCE_TRANSFER_TIMEOUT_SECONDS,
    FullPreviewRemoteError,
    FullPreviewSshBootstrap,
    safe_diagnostic,
)
from digital_ocean.scripts.python.live_preview_provider import LivePreviewConfig
from digital_ocean.scripts.python.preview_lease_v2 import FullPreviewLeaseStore


def private_file(path: Path, value: str) -> Path:
    path.write_text(value, encoding="utf-8")
    path.chmod(0o600)
    return path


def test_preview_lifecycle_precedes_serving_and_probe_catalog_is_read_only():
    import yaml

    root = Path(__file__).resolve().parents[2]
    script = (root / "digital_ocean/scripts/bash/full-preview-remote.sh").read_text()
    assert script.index('stage="django-migrations"') < script.index(
        'stage="preview-lifecycle-bootstrap"'
    )
    assert script.index('stage="preview-lifecycle-bootstrap"') < script.index('stage="compose-up"')
    assert 'export SITE_PROFILE="$site_profile"' in script
    assert '--site-profile "$site_profile"' in script
    assert '-e BASE2_PREVIEW_APPROVED_PROFILE="$site_profile"' in script
    assert (
        "-e BASE2_PREVIEW_LIFECYCLE_ENABLED=true --entrypoint python api -m api.scripts.ensure_preview_lifecycle"
        in script
    )
    compose = yaml.safe_load((root / "development.docker.yml").read_text())
    volumes = compose["services"]["celery-worker"]["volumes"]
    assert (
        "./shared/config/operations-probes-v1.json:/app/shared/config/operations-probes-v1.json:ro"
        in volumes
    )
    assert isinstance(
        json.loads((root / "shared/config/operations-probes-v1.json").read_text()), dict
    )


def application_inputs(tmp_path: Path) -> dict[str, Path]:
    return {
        "django_username": private_file(tmp_path / "django.username", "owner"),
        "django_email": private_file(tmp_path / "django.email", "owner@woodkilldev.com"),
        "django_password": private_file(tmp_path / "django.password", "django-safe-password"),
        "pgadmin_email": private_file(tmp_path / "pgadmin.email", "db@woodkilldev.com"),
        "pgadmin_password": private_file(tmp_path / "pgadmin.password", "pgadmin-safe-password"),
    }


def test_restricted_profile_excludes_scanners_and_propagates_mode():
    import yaml
    root = Path(__file__).resolve().parents[2]
    compose = yaml.safe_load((root / 'development.docker.yml').read_text())
    for name in ('api', 'celery-worker', 'celery-content-worker', 'celery-data-rights-worker', 'celery-email-worker', 'celery-beat'):
        assert 'BASE2_PREVIEW_MODE=${BASE2_PREVIEW_MODE:-full}' in compose['services'][name]['environment']
    for name in ('clamav', 'media-inspector'):
        assert compose['services'][name]['profiles'] == ['media-scan']
    script = (root / 'digital_ocean/scripts/bash/full-preview-remote.sh').read_text()
    assert 'preview_mode="${6:-full}"' in script
    assert 'if [[ "$preview_mode" == restricted ]]; then' in script
    assert 'compose=(docker compose --profile celery --project-name' in script
    assert 'if [[ "$preview_mode" == full ]]; then\ninspector_image_ref=' in script


def test_restricted_remote_requires_matching_receipt(tmp_path):
    calls = []
    def runner(argv, **kwargs):
        calls.append(argv)
        return SimpleNamespace(returncode=0, stderr='', stdout=json.dumps({
            'ok': True, 'mode': 'full-preview', 'secretValuesEmitted': 0,
        }))
    remote = FullPreviewSshBootstrap(
        known_hosts=tmp_path / 'known_hosts', owner_cidr='8.8.8.8/32',
        operator_auth=private_file(tmp_path / 'operator', 'fixture'),
        flower_auth=private_file(tmp_path / 'flower', 'fixture'),
        **application_inputs(tmp_path), preview_mode='restricted', runner=runner,
    )
    with pytest.raises(FullPreviewRemoteError, match='restricted bootstrap receipt'):
        remote.deploy('8.8.8.8', remote_config(tmp_path))
    assert shlex.split(calls[-1][-1])[0].endswith(" 'restricted'")
    # OpenSSH joins remote argv with spaces; the login shell must receive the
    # entire script as bash -c's single argument, not execute its tail itself.
    remote_argv = shlex.split(" ".join(calls[-1][-3:]))
    assert len(remote_argv) == 3
    assert remote_argv[:2] == ["bash", "-lc"]
    assert remote_argv[2].startswith("set -euo pipefail; ")


def remote_config(tmp_path: Path) -> LivePreviewConfig:
    archive = private_file(tmp_path / "source.tar", "archive")
    key = private_file(tmp_path / "id_ed25519", "key")
    return LivePreviewConfig(
        source_commit="a" * 40,
        plan_digest="b" * 64,
        archive_sha256=hashlib.sha256(archive.read_bytes()).hexdigest(),
        source_archive=archive,
        ssh_private_key=key,
        ssh_key_id=77,
        droplet_name="base2-full-preview",
        region="fra1",
        size="s-2vcpu-4gb",
        image="ubuntu-24-04-x64",
        zone="woodkilldev.com",
        record_name="admin",
        fqdn="admin.woodkilldev.com",
        admission_tag="base2-full-20260826-001",
    )


@pytest.mark.parametrize("kind", ["private", "public", "symlink", "missing"])
def test_optional_application_owner_requires_private_real_file(tmp_path, kind):
    owner = private_file(tmp_path / "application-owner.json", "{}")
    if kind == "public":
        owner.chmod(0o644)
    elif kind == "symlink":
        link = tmp_path / "owner-link"
        link.symlink_to(owner)
        owner = link
    elif kind == "missing":
        owner = tmp_path / "missing"
    kwargs = dict(
        known_hosts=tmp_path / "known_hosts",
        owner_cidr="8.8.8.8/32",
        operator_auth=private_file(tmp_path / "operator", "synthetic"),
        flower_auth=private_file(tmp_path / "flower", "synthetic"),
        application_owner=owner,
        **application_inputs(tmp_path),
    )
    if kind == "private":
        remote = FullPreviewSshBootstrap(**kwargs)
        assert (owner, "/run/base2-owner.json") in remote.application_inputs
    else:
        with pytest.raises(FullPreviewRemoteError, match="owner-only real file"):
            FullPreviewSshBootstrap(**kwargs)


def test_cli_policy_and_probe_entrypoints(tmp_path, monkeypatch, capsys):
    assert (
        full_preview_cli.main(
            ["policy", "--domain", "woodkilldev.com", "--owner-cidr", "8.8.8.8/32"]
        )
        == 0
    )
    policy = json.loads(capsys.readouterr().out)
    assert policy["status"] == "ready_for_live_approval"
    assert len(policy["policyDigest"]) == 64
    assert policy["profileId"] == "base2-obsidian"
    assert full_preview_cli.main([
        "policy", "--site-profile", "ember-studio", "--domain", "woodkilldev.com",
        "--owner-cidr", "8.8.8.8/32",
    ]) == 0
    alternate = json.loads(capsys.readouterr().out)
    assert alternate["profileId"] == "ember-studio"
    assert alternate["policyDigest"] != policy["policyDigest"]

    username = private_file(tmp_path / "username", "owner")
    password = private_file(tmp_path / "password", "secret")
    monkeypatch.setattr(
        full_preview_cli,
        "verify_full_preview",
        lambda *args, **kwargs: {"ok": True, "routeCount": 8},
    )
    assert (
        full_preview_cli.main(
            [
                "probe",
                "--domain",
                "woodkilldev.com",
                "--ip-address",
                "8.8.8.8",
                "--owner-cidr",
                "8.8.4.4/32",
                "--username-file",
                str(username),
                "--password-file",
                str(password),
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["routeCount"] == 8

    password.chmod(0o644)
    with pytest.raises(ValueError, match="owner-only"):
        full_preview_cli._private_text(password, "password")


def test_expiry_token_provider_and_main(tmp_path, monkeypatch, capsys):
    credential = private_file(
        tmp_path / "credential.json", json.dumps({"secrets": {"DO_API_TOKEN": "token"}})
    )
    assert full_preview_expire._token(credential) == "token"
    private_file(credential, json.dumps({"secrets": {}}))
    with pytest.raises(ExpiryError, match="unavailable"):
        full_preview_expire._token(credential)
    credential.chmod(0o644)
    with pytest.raises(ExpiryError, match="owner-only"):
        full_preview_expire._token(credential)

    class NotFound(Exception):
        status_code = 404

    class Droplets:
        def __init__(self):
            self.deleted = []

        def get(self, resource_id):
            if resource_id == 404:
                raise NotFound()
            return {
                "droplet": {
                    "id": resource_id,
                    "name": "preview",
                    "tags": ["z", "a"],
                    "size": {"slug": "s-2vcpu-4gb"},
                    "created_at": "now",
                }
            }

        def delete(self, resource_id):
            self.deleted.append(resource_id)

        def list(self, tag_name=None):
            return {"droplets": [self.get(7)["droplet"]]}

    class Domains:
        def __init__(self):
            self.deleted = []

        def list_records(self, domain):
            return {"domain_records": [{"id": 9, "type": "A", "name": "@", "data": "8.8.8.8"}]}

        def delete_record(self, domain, record_id):
            self.deleted.append((domain, record_id))

    client = SimpleNamespace(droplets=Droplets(), domains=Domains())
    provider = LeaseDigitalOceanProvider(client)
    assert provider.get_droplet("7")["tags"] == ["a", "z"]
    assert provider.get_droplet("404") is None
    assert provider.list_owned_droplets("run")[0]["id"] == "7"
    provider.delete_droplet("7")
    assert client.droplets.deleted == [7]
    assert provider.get_dns_record("woodkilldev.com", "9")["state"] == "bound"
    assert provider.get_dns_record("woodkilldev.com", "10") is None
    provider.delete_dns_record("woodkilldev.com", "9")
    assert client.domains.deleted == [("woodkilldev.com", 9)]

    credential.chmod(0o600)
    private_file(credential, json.dumps({"secrets": {"DO_API_TOKEN": "token"}}))
    monkeypatch.setattr(full_preview_expire, "DigitalOceanHttpClient", lambda token: client)
    monkeypatch.setattr(
        full_preview_expire,
        "teardown_full_preview",
        lambda *args, **kwargs: {
            "state": "destroyed",
            "runId": "base2-full-20260826-001",
            "mutationCounts": {"dropletsDeleted": 1, "dnsRecordsDeleted": 6},
        },
    )
    assert (
        full_preview_expire.main(
            [
                "--state-root",
                str(tmp_path / "state"),
                "--run-id",
                "base2-full-20260826-001",
                "--credential-file",
                str(credential),
                "--early-approved",
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["ok"] is True


def _scanner_lease(run_id: str, *, expires_at: datetime) -> dict:
    armed_at = expires_at - timedelta(hours=1)
    return {
        "schemaVersion": 2,
        "runId": run_id,
        "state": "live-verified",
        "armedAt": armed_at.isoformat().replace("+00:00", "Z"),
        "expiresAt": expires_at.isoformat().replace("+00:00", "Z"),
        "sourceCommit": "a" * 40,
        "sourceArchiveSha256": "b" * 64,
        "profileId": "base2-obsidian",
        "profileDigest": "c" * 64,
        "droplet": None,
        "dnsRecords": [],
        "ownerAdmissionDigest": "d" * 64,
        "certificateMode": "letsencrypt-staging-only",
        "budgetCeilingUsd": "0.25",
        "lastError": None,
        "mutationCounts": {"dropletsDeleted": 0, "dnsRecordsDeleted": 0},
    }


def test_expiry_scanner_destroys_only_expired_integrity_bound_leases(tmp_path):
    now = datetime(2026, 9, 8, 12, tzinfo=UTC)
    store = FullPreviewLeaseStore(tmp_path / "leases")
    expired = "base2-full-20260908-expired"
    pending = "base2-full-20260908-pending"
    store.create(_scanner_lease(expired, expires_at=now - timedelta(minutes=1)))
    store.create(_scanner_lease(pending, expires_at=now + timedelta(minutes=1)))

    class NoResources:
        def list_owned_droplets(self, run_id):
            assert run_id == expired
            return []

        def __getattr__(self, name):
            raise AssertionError(f"provider should not be called: {name}")

    result = full_preview_expire.scan_expired_previews(tmp_path / "leases", NoResources(), now=now)
    assert result == {
        "ok": True,
        "scanned": 2,
        "destroyed": [expired],
        "pending": [pending],
        "secretValuesEmitted": 0,
    }
    assert store.load(expired)["state"] == "destroyed"
    assert store.load(pending)["state"] == "live-verified"


def test_expiry_scanner_rejects_unsafe_or_unbounded_inventory(tmp_path):
    root = tmp_path / "leases"
    root.mkdir(mode=0o700)
    (root / "unsafe.json").symlink_to(tmp_path / "outside")
    with pytest.raises(ExpiryError, match="unsafe member"):
        full_preview_expire.scan_expired_previews(
            root, object(), now=datetime(2026, 9, 8, tzinfo=UTC)
        )
    (root / "unsafe.json").unlink()
    for index in range(3):
        (root / f"base2-full-20260908-{index:03d}.json").write_text("{}")
    with pytest.raises(ExpiryError, match="bounded scan capacity"):
        full_preview_expire.scan_expired_previews(
            root,
            object(),
            now=datetime(2026, 9, 8, tzinfo=UTC),
            maximum_leases=2,
        )


def test_remote_bootstrap_deploy_health_and_failures(tmp_path):
    operator = private_file(tmp_path / "operator", "owner:$apr1$abc$hash")
    flower = private_file(tmp_path / "flower", "flower:$apr1$def$hash")
    calls = []

    def runner(argv, **kwargs):
        calls.append(argv)
        if (
            argv[0] == "ssh"
            and argv[-1] == "true"
            and sum(1 for row in calls if row[-1] == "true") == 1
        ):
            return SimpleNamespace(returncode=1, stdout="", stderr="waiting")
        if argv[0] == "ssh" and "bash" in argv:
            return SimpleNamespace(
                returncode=0,
                stdout='noise\n{"ok":true,"mode":"full-preview","secretValuesEmitted":0}\n',
                stderr="",
            )
        if argv[0] == "curl":
            return SimpleNamespace(returncode=0, stdout="200", stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    remote = FullPreviewSshBootstrap(
        known_hosts=tmp_path / "ssh" / "known_hosts",
        owner_cidr="8.8.4.4/32",
        operator_auth=operator,
        flower_auth=flower,
        **application_inputs(tmp_path),
        runner=runner,
        sleep=lambda _: None,
        attempts=2,
    )
    config = remote_config(tmp_path)
    remote.deploy("8.8.8.8", config)
    assert remote.health("8.8.8.8", "woodkilldev.com") is True
    assert sum(1 for call in calls if call[0] == "scp") == 8
    assert (tmp_path / "ssh" / "known_hosts").stat().st_mode & 0o777 == 0o600

    with pytest.raises(FullPreviewRemoteError, match="digest"):
        remote.deploy("8.8.8.8", replace(config, archive_sha256="0" * 64))
    with pytest.raises(FullPreviewRemoteError, match="attempts"):
        FullPreviewSshBootstrap(
            known_hosts=tmp_path / "known2",
            owner_cidr="8.8.4.4/32",
            operator_auth=operator,
            flower_auth=flower,
            **application_inputs(tmp_path),
            attempts=0,
        )


def test_remote_bootstrap_failure_retains_only_bounded_redacted_diagnostics(tmp_path):
    operator = private_file(tmp_path / "operator", "owner:$apr1$abc$hash")
    flower = private_file(tmp_path / "flower", "flower:$apr1$def$hash")

    def runner(argv, **kwargs):
        if argv[0] == "ssh" and (argv[-1] == "true" or argv[-1].startswith("test ! -e /etc/preview-evidence/managed")):
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        if argv[0] == "scp":
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        return SimpleNamespace(
            returncode=17,
            stdout="build stage api failed\nTOKEN=abcdefghijklmnopqrstuvwxyz0123456789\n",
            stderr="password=never-print\nexecutor returned non-zero\nfull-preview-stage-failed:compose-build exit=17\n",
        )

    remote = FullPreviewSshBootstrap(
        known_hosts=tmp_path / "known_hosts",
        owner_cidr="8.8.4.4/32",
        operator_auth=operator,
        flower_auth=flower,
        **application_inputs(tmp_path),
        runner=runner,
        attempts=1,
    )
    with pytest.raises(FullPreviewRemoteError, match="exit=17") as failure:
        remote.deploy("8.8.8.8", remote_config(tmp_path))
    message = str(failure.value)
    assert failure.value.stage == "compose-build"
    assert failure.value.exit_code == 17
    assert failure.value.reason == "nonzero-exit"
    assert "executor returned non-zero" in message
    assert "never-print" not in message
    assert "abcdefghijklmnopqrstuvwxyz0123456789" not in message
    assert "[redacted" in message

    bounded = safe_diagnostic("\n".join(f"safe line {index}" for index in range(20)), "")
    assert "safe line 9" in bounded and "safe line 8" not in bounded

    noisy = safe_diagnostic(
        "\n".join(f"apt output {index}" for index in range(100)),
        "full-preview-stage-failed:docker-start exit=1",
    )
    assert "full-preview-stage-failed:docker-start exit=1" in noisy
    assert len(noisy) <= 2000

    current_stage = safe_diagnostic("full-preview-stage:traefik-policy", "")
    assert "full-preview-stage:traefik-policy" in current_stage

    terminal = safe_diagnostic(
        "\n".join(f"build output {index}" for index in range(100)),
        "compose startup failed safely",
    )
    assert "compose startup failed safely" in terminal
    assert "build output 88" not in terminal


@pytest.mark.parametrize("stage", ["ssh-readiness", "source-transfer", "private-input-transfer"])
@pytest.mark.parametrize("timeout", [False, True])
def test_transport_failures_retain_only_typed_metadata(tmp_path, stage, timeout):
    transfers = 0

    def runner(argv, **kwargs):
        nonlocal transfers
        if argv[0] == "scp":
            transfers += 1
        current = ("ssh-readiness" if argv[0] == "ssh" else
                   "source-transfer" if transfers == 1 else "private-input-transfer")
        if current == stage:
            if timeout:
                raise subprocess.TimeoutExpired(argv, 15, output="password=private-value")
            return SimpleNamespace(returncode=23, stdout="private-value", stderr="password=private-value")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    remote = FullPreviewSshBootstrap(
        known_hosts=tmp_path / "known_hosts", owner_cidr="8.8.4.4/32",
        operator_auth=private_file(tmp_path / "operator", "private"),
        flower_auth=private_file(tmp_path / "flower", "private"),
        **application_inputs(tmp_path), runner=runner, attempts=1,
    )
    with pytest.raises(FullPreviewRemoteError) as failure:
        remote.deploy("8.8.8.8", remote_config(tmp_path))
    assert failure.value.stage == stage
    assert failure.value.reason == ("timeout" if timeout else "nonzero-exit")
    assert failure.value.exit_code == (None if timeout else 23)
    assert "private-value" not in str(failure.value)


@pytest.mark.parametrize("receipt", ["", "invalid", "[]", "null", "42", '{}'])
def test_bad_bootstrap_receipts_have_typed_failure(tmp_path, receipt):
    def runner(argv, **kwargs):
        return SimpleNamespace(returncode=0, stdout=receipt, stderr="")

    remote = FullPreviewSshBootstrap(
        known_hosts=tmp_path / "known_hosts", owner_cidr="8.8.4.4/32",
        operator_auth=private_file(tmp_path / "operator", "private"),
        flower_auth=private_file(tmp_path / "flower", "private"),
        **application_inputs(tmp_path), runner=runner, attempts=1,
    )
    with pytest.raises(FullPreviewRemoteError) as failure:
        remote.deploy("8.8.8.8", remote_config(tmp_path))
    assert failure.value.stage == "bootstrap-receipt"


@pytest.mark.parametrize("timeout", [False, True])
def test_warmup_cause_survives_real_remote_error_adapter(tmp_path, timeout):
    def runner(argv, **kwargs):
        if argv[0] == "ssh" and "bash" in argv:
            stderr = "full-preview-stage:clamav-warmup\nfull-preview-warmup-cause:deadline\n"
            if timeout:
                raise subprocess.TimeoutExpired(argv, 2700, stderr=stderr.encode())
            return SimpleNamespace(returncode=4, stdout="", stderr=stderr)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    remote = FullPreviewSshBootstrap(
        known_hosts=tmp_path / "known_hosts", owner_cidr="8.8.4.4/32",
        operator_auth=private_file(tmp_path / "operator", "private"),
        flower_auth=private_file(tmp_path / "flower", "private"),
        **application_inputs(tmp_path), runner=runner, attempts=1,
    )
    with pytest.raises(FullPreviewRemoteError) as failure:
        remote.deploy("8.8.8.8", remote_config(tmp_path))
    assert failure.value.stage == "clamav-warmup"
    assert failure.value.warmup_cause == "deadline"
    assert failure.value.reason == ("timeout" if timeout else "nonzero-exit")


def test_remote_bootstrap_uses_bounded_size_appropriate_transfer_timeouts(tmp_path):
    operator = private_file(tmp_path / "operator", "owner:$apr1$abc$hash")
    flower = private_file(tmp_path / "flower", "flower:$apr1$def$hash")
    calls = []

    def runner(argv, **kwargs):
        calls.append((argv, kwargs))
        if argv[0] == "ssh" and "bash" in argv:
            return SimpleNamespace(
                returncode=0,
                stdout='{"ok":true,"mode":"full-preview","secretValuesEmitted":0}\n',
                stderr="",
            )
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    remote = FullPreviewSshBootstrap(
        known_hosts=tmp_path / "known_hosts",
        owner_cidr="8.8.4.4/32",
        operator_auth=operator,
        flower_auth=flower,
        **application_inputs(tmp_path),
        runner=runner,
        attempts=1,
    )
    config = remote_config(tmp_path)
    remote.deploy("8.8.8.8", config)
    transfers = [(argv, kwargs) for argv, kwargs in calls if argv[0] == "scp"]
    assert transfers[0][1]["timeout"] == SOURCE_TRANSFER_TIMEOUT_SECONDS
    assert all(
        kwargs["timeout"] == PRIVATE_TRANSFER_TIMEOUT_SECONDS for _argv, kwargs in transfers[1:]
    )
    bootstrap = [(argv, kwargs) for argv, kwargs in calls if argv[0] == "ssh" and "bash" in argv]
    assert bootstrap[0][1]["timeout"] == REMOTE_BOOTSTRAP_TIMEOUT_SECONDS == 2700

    def timeout_runner(argv, **kwargs):
        if argv[0] == "scp":
            raise subprocess.TimeoutExpired(argv, kwargs["timeout"])
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    remote.runner = timeout_runner
    with pytest.raises(FullPreviewRemoteError, match="bounded private preview transfer timed out"):
        remote.deploy("8.8.8.8", config)

    def bootstrap_timeout_runner(argv, **kwargs):
        if argv[0] == "ssh" and "bash" in argv:
            raise subprocess.TimeoutExpired(
                argv,
                kwargs["timeout"],
                output=b"safe progress\n",
                stderr=b"full-preview-stage-failed:service-health exit=124\n",
            )
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    remote.runner = bootstrap_timeout_runner
    with pytest.raises(
        FullPreviewRemoteError,
        match="bounded full preview bootstrap timed out.*full-preview-stage-failed:service-health exit=124",
    ):
        remote.deploy("8.8.8.8", config)


def test_remote_django_migration_bypasses_serving_entrypoint():
    script = (
        Path(__file__).resolve().parents[2] / "digital_ocean/scripts/bash/full-preview-remote.sh"
    ).read_text()
    assert "run --rm --no-deps --entrypoint python api-migrate -m api.scripts.migrate" in script
    assert "run --rm --no-deps --entrypoint python django manage.py migrate --noinput" in script


def test_live_main_constructs_exact_dependencies(tmp_path, monkeypatch, capsys):
    credential = private_file(
        tmp_path / "credential.json", json.dumps({"secrets": {"DO_API_TOKEN": "token"}})
    )
    archive = private_file(tmp_path / "source.tar", "archive")
    key = private_file(tmp_path / "key", "key")
    operator = private_file(tmp_path / "operator", "operator")
    flower = private_file(tmp_path / "flower", "flower")
    username = private_file(tmp_path / "username", "owner")
    password = private_file(tmp_path / "password", "secret")
    app_inputs = application_inputs(tmp_path)
    client = object()
    remote = object()
    monkeypatch.setattr(full_preview_live, "DigitalOceanHttpClient", lambda token: client)
    monkeypatch.setattr(full_preview_live, "FullPreviewSshBootstrap", lambda **kwargs: remote)

    def fake_launch(**kwargs):
        assert kwargs["client"] is client and kwargs["remote"] is remote
        assert kwargs["probe_username"] == "owner"
        return {"ok": True, "status": "live-verified"}

    monkeypatch.setattr(full_preview_live, "launch", fake_launch)
    assert (
        full_preview_live.main(
            [
                "--credential-file",
                str(credential),
                "--source-archive",
                str(archive),
                "--ssh-private-key",
                str(key),
                "--ssh-key-id",
                "77",
                "--operator-auth-file",
                str(operator),
                "--flower-auth-file",
                str(flower),
                "--probe-username-file",
                str(username),
                "--probe-password-file",
                str(password),
                "--django-username-file",
                str(app_inputs["django_username"]),
                "--django-email-file",
                str(app_inputs["django_email"]),
                "--django-password-file",
                str(app_inputs["django_password"]),
                "--pgadmin-email-file",
                str(app_inputs["pgadmin_email"]),
                "--pgadmin-password-file",
                str(app_inputs["pgadmin_password"]),
                "--source-commit",
                "a" * 40,
                "--profile-digest",
                "b" * 64,
                "--domain",
                "woodkilldev.com",
                "--owner-cidr",
                "8.8.4.4/32",
                "--run-id",
                "base2-full-20260826-001",
                "--state-root",
                str(tmp_path / "state"),
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["status"] == "live-verified"


def test_live_private_helpers_and_cleanup_reconciliation(tmp_path):
    secret = private_file(tmp_path / "secret", "value")
    assert full_preview_live._private(secret, "secret") == "value"
    secret.write_text("", encoding="utf-8")
    with pytest.raises(full_preview_live.FullPreviewLaunchError, match="empty"):
        full_preview_live._private(secret, "secret")
    receipt = tmp_path / "receipt.json"
    full_preview_live._write(receipt, {"ok": True})
    assert json.loads(receipt.read_text())["ok"] is True
    assert receipt.stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize(
    ("value", "email"),
    [
        ("canary", False),
        ("demo@woodkilldev.com", True),
        ("owner@example.com", True),
        ("fixture@example.org", True),
    ],
)
def test_live_owner_identity_rejects_fixture_accounts(tmp_path, value, email):
    identity = private_file(tmp_path / "identity", value)
    with pytest.raises(full_preview_live.FullPreviewLaunchError, match="preview owner"):
        full_preview_live._owner_identity(identity, "identity", email=email)


def test_live_owner_identity_accepts_owner_accounts(tmp_path):
    username = private_file(tmp_path / "username", "woodkill")
    email = private_file(tmp_path / "email", "owner@woodkilldev.com")
    assert full_preview_live._owner_identity(username, "username") == "woodkill"
    assert full_preview_live._owner_identity(email, "email", email=True) == "owner@woodkilldev.com"


def test_bootstrap_binds_site_and_archive_before_acceptance(tmp_path):
    calls = []
    config = replace(remote_config(tmp_path), site_profile="ember-studio", profile_digest="d" * 64)
    receipt = {
        "ok": True, "mode": "full-preview", "secretValuesEmitted": 0,
        "profileId": config.site_profile, "profileDigest": config.profile_digest,
        "sourceCommit": config.source_commit, "sourceArchiveSha256": config.archive_sha256,
    }

    def runner(argv, **kwargs):
        calls.append(argv)
        return SimpleNamespace(returncode=0, stderr="", stdout=json.dumps(receipt))

    remote = FullPreviewSshBootstrap(
        known_hosts=tmp_path / "known_hosts", owner_cidr="8.8.8.8/32",
        operator_auth=private_file(tmp_path / "operator", "fixture"),
        flower_auth=private_file(tmp_path / "flower", "fixture"),
        **application_inputs(tmp_path), runner=runner,
    )
    remote.deploy("8.8.8.8", config)
    command = shlex.split(calls[-1][-1])[0]
    assert command.endswith(f" 'full' 'ember-studio' '{config.profile_digest}'")
    receipt["profileId"] = "base2-obsidian"
    with pytest.raises(FullPreviewRemoteError, match="profile or source mismatch"):
        remote.deploy("8.8.8.8", config)
    calls.clear()
    with pytest.raises(FullPreviewRemoteError, match="profile"):
        remote.deploy("8.8.8.8", replace(config, site_profile="../other"))
    assert calls == []
