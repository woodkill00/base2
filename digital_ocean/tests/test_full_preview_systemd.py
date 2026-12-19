from pathlib import Path
import subprocess
import pytest

ROOT = Path(__file__).resolve().parents[2]

@pytest.mark.parametrize("state,health,oom,cause", [
    ("running", "healthy", "false", None),
    ("running", "starting", "true", "oom"),
    ("exited", "starting", "false", "exited"),
    ("running", "unhealthy", "false", "unhealthy"),
    ("running", "starting", "false", "deadline"),
])
def test_actual_warmup_shell_is_bounded_and_fail_closed(state, health, oom, cause):
    source = (ROOT / "digital_ocean/scripts/bash/full-preview-remote.sh").read_text()
    block = source.split('stage="clamav-warmup";', 1)[1].split(
        "unset clamav_id clamav_state clamav_health clamav_oom", 1
    )[0]
    # Fixed mock operations only; execute the actual production polling branch.
    prelude = f"""
set -euo pipefail
stage=clamav-warmup
fail_stage() {{ exit "$1"; }}
compose_mock() {{ if [[ "$1" == ps ]]; then echo synthetic; fi; }}
compose=(compose_mock)
docker() {{
  case "$3" in
    *OOMKilled*) echo {oom};;
    *Health*) echo {health};;
    *Status*) echo {state};;
    *) exit 99;;
  esac
}}
count=0
sleep() {{ [[ "$1" == 2 ]]; count=$((count + 1)); [[ "$count" -le 179 ]]; }}
"""
    result = subprocess.run(["bash", "-c", prelude + block],
                            capture_output=True, text=True, timeout=5)
    assert result.returncode == (4 if cause else 0), result.stderr
    if cause:
        assert result.stderr.count(f"full-preview-warmup-cause:{cause}") == 1
    else:
        assert "full-preview-warmup-cause:" not in result.stderr

def test_cold_antivirus_grace_matches_bounded_warmup_without_relaxing_readiness():
    import yaml
    for filename in ("local.docker.yml", "development.docker.yml"):
        service = yaml.safe_load((ROOT / filename).read_text())["services"]["clamav"]
        assert service["healthcheck"]["start_period"] == "6m"
        assert service["healthcheck"]["retries"] == 5
        assert "base2-clamav-health" in " ".join(service["healthcheck"]["test"])
        assert service["mem_limit"] == "1024m"
    script = (ROOT / "digital_ocean/scripts/bash/full-preview-remote.sh").read_text()
    assert "seq 1 180" in script and "sleep 2" in script
    for reason in ("oom", "exited", "unhealthy", "deadline"):
        assert f"full-preview-warmup-cause:{reason}" in script


def test_expiry_timer_calls_one_unified_lifecycle_operation():
    service = (ROOT / "digital_ocean/systemd/base2-full-preview-expiry@.service").read_text()
    timer = (ROOT / "digital_ocean/systemd/base2-full-preview-expiry@.timer").read_text()
    assert "full_preview_expire" in service
    assert (
        "/usr/bin/flock --exclusive /var/lib/base2/full-preview/.expiry-operation.lock" in service
    )
    assert "--run-id %i" in service
    assert "--early-approved" not in service
    assert "ProtectSystem=strict" in service and "NoNewPrivileges=yes" in service
    assert "Persistent=true" in timer
    assert "Unit=base2-full-preview-expiry@%i.service" in timer


def test_timer_has_no_parallel_or_legacy_dns_cleanup_command():
    combined = "\n".join(
        path.read_text()
        for path in (ROOT / "digital_ocean/systemd").glob("base2-full-preview-expiry@.*")
    )
    assert "delete_record" not in combined
    assert "destroy_droplet" not in combined
    assert combined.count("ExecStart=") == 1


def test_remote_bootstrap_identifies_every_silent_failure_stage_without_values():
    script = (ROOT / "digital_ocean/scripts/bash/full-preview-remote.sh").read_text()
    assert "full-preview-stage-failed:%s exit=%s" in script
    for stage in (
        "cloud-init-wait",
        "docker-install",
        "docker-start",
        "swap-admission",
        "env-render",
        "acme-bootstrap",
        "compose-build",
        "clamav-warmup",
        "compose-up",
        "api-migrations",
        "service-inventory",
        "service-health",
        "traefik-policy",
        "receipt",
    ):
        assert f'stage="{stage}"' in script
    assert "password" not in script.split("full-preview-stage-failed", 1)[1].split("ERR", 1)[0]


def test_remote_renderer_runs_as_repository_module_on_a_fresh_host():
    script = (ROOT / "digital_ocean/scripts/bash/full-preview-remote.sh").read_text()
    assert 'cd "$repo_root"' in script
    assert "python3 -m digital_ocean.scripts.python.render_full_preview_env" in script
    assert (
        'python3 "$repo_root/digital_ocean/scripts/python/render_full_preview_env.py"' not in script
    )


def test_remote_bootstrap_applies_api_migrations_before_acceptance():
    script = (ROOT / "digital_ocean/scripts/bash/full-preview-remote.sh").read_text()
    assert "--entrypoint python api-migrate -m api.scripts.migrate" in script
    assert script.index('stage="api-migrations"') < script.index('stage="service-inventory"')
    assert script.index('stage="api-migrations"') < script.index('stage="receipt"')


def test_media_enabled_preview_builds_and_starts_isolated_inspector_with_image_identity():
    script = (ROOT / "digital_ocean/scripts/bash/full-preview-remote.sh").read_text()
    example = (ROOT / ".env.example").read_text()
    validator = (ROOT / "scripts/python/validate_compose_config.py").read_text()
    assert "--profile celery --profile media-scan" in script
    assert "openssl genpkey -algorithm ED25519" in script
    assert "'/^MEDIA_INSPECTOR_SIGNING_KEY=/d'" in script
    assert 'inspector_image_ref="${project}-media-inspector"' in script
    assert "docker image inspect --format '{{.Id}}'" in script
    assert "inspector_image_id#sha256:" in script
    assert "running_inspector_image" in script
    assert '[[ "$running_inspector_image" == "$inspector_image_id" ]]' in script
    assert 'rm -f -- "$inspector_private_pem"' in script
    assert "|| fail_stage 3" in script
    assert '"${compose[@]}" up -d --no-build clamav' in script
    assert "'{{.State.OOMKilled}}'" in script
    assert (
        '[[ "$clamav_state" == "running" && "$clamav_health" == "healthy" && "$clamav_oom" == "false" ]]'
        in script
    )
    assert script.index('stage="clamav-warmup"') < script.index('stage="compose-up"')
    assert 'swap_file="/swapfile"' in script
    assert 'fallocate -l 2G "$swap_file"' in script
    assert 'chmod 600 "$swap_file"' in script
    assert '[[ "$swap_size" -eq 2147483648 ]]' in script
    assert 'swapon "$swap_file"' in script
    assert script.index('stage="swap-admission"') < script.index('stage="compose-build"')
    for key in (
        "MEDIA_INSPECTOR_SIGNING_KEY=",
        "MEDIA_INSPECTOR_VERIFY_KEY=",
        "MEDIA_INSPECTOR_BUILD_IDENTITY=",
    ):
        assert example.count(key) == 1
        assert key + "\n" in example
    assert "ephemeral_inspector_attestation" in validator
    assert '"media-inspector", "celery-worker", "celery-beat"' in validator
    assert '"--profile", "media-scan"' in validator


def test_remote_bootstrap_accepts_only_the_successful_workspace_role_one_shot():
    script = (ROOT / "digital_ocean/scripts/bash/full-preview-remote.sh").read_text()
    assert '"${compose[@]}" run --rm workspace-db-role' in script
    assert 'COMPOSE_PARALLEL_LIMIT=2' in script
    assert "full-preview-stage:%s\\n" in script
    assert 'run --rm --no-deps workspace-db-role' not in script
    assert (
        '"${compose[@]}" run --rm --no-deps --entrypoint python api-migrate -m api.scripts.migrate'
        in script
    )
    assert '-e DB_USER="$POSTGRES_USER"' not in script
    assert '-e DB_PASSWORD="$POSTGRES_PASSWORD"' not in script
    assert "one_shot_services=(workspace-db-role media-inspector-spool-init)" in script
    assert '"${compose[@]}" ps -a -q "$service"' in script
    assert '"${compose[@]}" ps -q "$service"' not in script
    assert "'{{.State.ExitCode}}'" in script
    assert '[[ "$state" == "exited" && "$exit_code" == "0" ]]' in script
    assert 'pending+=("$service:$state:exit-$exit_code")' in script
    assert script.index(
        "one_shot_services=(workspace-db-role media-inspector-spool-init)"
    ) < script.index('stage="service-health"')
    assert script.index('stage="database-role-bootstrap"') < script.index(
        'stage="api-migrations"'
    )
    assert script.index('stage="api-migrations"') < script.index('stage="django-migrations"')
    assert script.index('stage="django-migrations"') < script.index('stage="compose-up"')


@pytest.mark.parametrize("extra,status,expected", [
    ("", 0, 0), ("", 1, 3), ("api", 0, 3), ("bad/service", 0, 3),
])
def test_inventory_rejects_partial_or_ambiguous_results(extra, status, expected):
    script = (ROOT / "digital_ocean/scripts/bash/full-preview-remote.sh").read_text()
    block = script[script.index('stage="service-inventory"'):script.index('one_shot_services=')]
    assert "logs --tail" not in script
    mock = """
set -eu
fail_stage() { exit "$1"; }
fake_inventory() {
  echo synthetic-sensitive-error >&2
  printf '%s\n' react-app api traefik redis postgres "$extra"
  return "$status"
}
compose=(fake_inventory)
"""
    result = subprocess.run(["bash", "-c", mock + block], env={"extra":extra,"status":str(status)},
                            capture_output=True, timeout=3)
    assert result.returncode == expected
    assert b"synthetic-sensitive-error" not in result.stderr
