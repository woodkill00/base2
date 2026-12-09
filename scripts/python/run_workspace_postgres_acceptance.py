#!/usr/bin/env python3
from __future__ import annotations

import os
import re
import secrets
import subprocess
import sys
import time
from pathlib import Path

if __package__:
    from .workspace_native_coverage import report_path, save_report
else:
    from workspace_native_coverage import report_path, save_report

POSTGRES_IMAGE = (
    "mirror.gcr.io/library/postgres@sha256:"
    "075f7ba66bc9b3ce7d6b8b635208ff61cd7cf1a67d71ec530eec5d7ae0cbe571"
)
MAX_NATIVE_ATTEMPTS = 3
NATIVE_FAILURES = {134, 139}


def cleanup_containers(names, *, primary_failure=False):
    """Try every owned cleanup; report failures without masking the original error."""
    failed = False
    for name in names:
        try:
            result = subprocess.run(
                ["docker", "rm", "--force", name],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=30,
                check=False,
            )
            failed = failed or result.returncode != 0
        except (OSError, subprocess.TimeoutExpired):
            failed = True
    if failed:
        print("disposable_container_cleanup_failed", file=sys.stderr, flush=True)
        if not primary_failure:
            raise RuntimeError("disposable_container_cleanup_failed")


def run(command, **kwargs):
    try:
        return subprocess.run(command, check=True, **kwargs)
    except subprocess.CalledProcessError as exc:
        # Docker argv contains disposable credentials. Never echo them on failure.
        raise subprocess.CalledProcessError(exc.returncode, ["postgres-acceptance-stage"]) from None


def run_idempotent_native_safe(command, **kwargs):
    """Retry only a disposable idempotent command after a native process crash."""

    for attempt in range(1, MAX_NATIVE_ATTEMPTS + 1):
        result = subprocess.run(command, check=False, **kwargs)
        if result.returncode == 0:
            return result
        if result.returncode not in NATIVE_FAILURES or attempt == MAX_NATIVE_ATTEMPTS:
            raise subprocess.CalledProcessError(result.returncode, ["postgres-migration-stage"])
        print(
            f"Disposable migration recovered from native exit {result.returncode}; "
            f"retry {attempt + 1}/{MAX_NATIVE_ATTEMPTS}",
            flush=True,
        )
    raise RuntimeError("unreachable_native_retry_state")  # pragma: no cover


def main() -> None:
    if '--restore-security' in sys.argv[1:]:
        raise RuntimeError(
            'workspace_restore_requires_host_combined_dependencies_and_matching_postgres_clients; '
            'use_the_guarded_hosted_restore_acceptance_step'
        )
    root = Path(__file__).resolve().parents[2]
    coverage_run = os.environ.get("BASE2_WORKSPACE_COVERAGE_RUN")
    if coverage_run is not None:
        report_path(root, coverage_run).unlink(missing_ok=True)
    name = f"base2-workspace-postgres-{os.getpid()}"
    owner_password = secrets.token_urlsafe(32)
    api_runtime_password = secrets.token_urlsafe(32)
    runtime_password = secrets.token_urlsafe(32)
    worker_password = secrets.token_urlsafe(32)
    runtime_worker_password = secrets.token_urlsafe(32)
    email_worker_password = secrets.token_urlsafe(32)
    data_rights_worker_password = secrets.token_urlsafe(32)
    # The compose-built images track the current toolchain. The source under
    # test is still mounted read-only from the exact checkout below.
    django_image = os.getenv("WORKSPACE_ACCEPTANCE_DJANGO_IMAGE", "base2-local-django:latest")
    api_image = os.getenv("WORKSPACE_ACCEPTANCE_API_IMAGE", "base2-local-api:latest")
    started = False
    redis_name = f"{name}-redis"
    redis_started = False
    try:
        for image in (django_image, api_image):
            run(["docker", "image", "inspect", image], stdout=subprocess.DEVNULL)
        run(
            [
                "docker",
                "run",
                "--detach",
                "--rm",
                "--name",
                name,
                "--label",
                "base2.owner=feature-104-workspace-postgres",
                "-e",
                f"POSTGRES_PASSWORD={owner_password}",
                "-e",
                "POSTGRES_USER=base2",
                "-e",
                "POSTGRES_DB=base2",
                POSTGRES_IMAGE,
            ],
            stdout=subprocess.DEVNULL,
        )
        started = True
        consecutive_ready = 0
        for _ in range(40):
            ready = subprocess.run(
                [
                    "docker",
                    "exec",
                    name,
                    "pg_isready",
                    "-h",
                    "127.0.0.1",
                    "-U",
                    "base2",
                    "-d",
                    "base2",
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            if ready.returncode == 0:
                consecutive_ready += 1
                if consecutive_ready == 2:
                    break
            else:
                consecutive_ready = 0
            time.sleep(0.25)
        else:
            raise RuntimeError("workspace_postgres_not_ready")

        common = ["docker", "run", "--rm", "--network", f"container:{name}"]
        run(
            common
            + [
                "-v",
                f"{root}/postgres/bootstrap-workspace-role.sh:/bootstrap.sh:ro",
                "-e",
                "DB_HOST=127.0.0.1",
                "-e",
                "POSTGRES_USER=base2",
                "-e",
                f"POSTGRES_PASSWORD={owner_password}",
                "-e",
                "POSTGRES_DB=base2",
                "-e",
                "API_RUNTIME_DB_USER=base2_api_runtime",
                "-e",
                f"API_RUNTIME_DB_PASSWORD={api_runtime_password}",
                "-e",
                "WORKSPACE_DB_USER=base2_workspace_runtime",
                "-e",
                f"WORKSPACE_DB_PASSWORD={runtime_password}",
                "-e",
                "WORKSPACE_WORKER_DB_USER=base2_workspace_worker",
                "-e",
                f"WORKSPACE_WORKER_DB_PASSWORD={worker_password}",
                "-e",
                "RUNTIME_WORKER_DB_USER=base2_runtime_worker",
                "-e",
                f"RUNTIME_WORKER_DB_PASSWORD={runtime_worker_password}",
                "-e",
                "EMAIL_WORKER_DB_USER=base2_email_worker",
                "-e",
                f"EMAIL_WORKER_DB_PASSWORD={email_worker_password}",
                "-e",
                "DATA_RIGHTS_WORKER_DB_USER=base2_data_rights_worker",
                "-e",
                f"DATA_RIGHTS_WORKER_DB_PASSWORD={data_rights_worker_password}",
                POSTGRES_IMAGE,
                "/bin/sh",
                "/bootstrap.sh",
            ],
            stdout=subprocess.DEVNULL,
        )
        api_migration = common + [
            "--read-only",
            "--tmpfs",
            "/tmp:rw,noexec,nosuid,size=64m",
            "-v",
            f"{root}:/workspace:ro",
            "-w",
            "/workspace",
            "-e",
            "PYTHONPATH=/workspace",
            "-e",
            "DB_HOST=127.0.0.1",
            "-e",
            "DB_PORT=5432",
            "-e",
            "DB_NAME=base2",
            "-e",
            "DB_USER=base2",
            "-e",
            f"DB_PASSWORD={owner_password}",
            "--entrypoint",
            "python",
            api_image,
            "-m",
            "api.scripts.migrate",
        ]
        run(api_migration, stdout=subprocess.DEVNULL)
        django_migration = common + [
            "--read-only",
            "--tmpfs",
            "/tmp:rw,noexec,nosuid,size=64m",
            "-v",
            f"{root}:/workspace:ro",
            "-w",
            "/workspace/django",
            "-e",
            "PYTHONPATH=/workspace/django",
            "-e",
            "DJANGO_SETTINGS_MODULE=project.settings.base",
            "-e",
            "PYTHONHASHSEED=0",
            "-e",
            "PYTHONMALLOC=malloc",
            "-e",
            "DB_HOST=127.0.0.1",
            "-e",
            "DB_PORT=5432",
            "-e",
            "DB_NAME=base2",
            "-e",
            "DB_USER=base2",
            "-e",
            f"DB_PASSWORD={owner_password}",
            "-e",
            "WORKSPACE_DB_USER=base2_workspace_runtime",
            "-e",
            "API_RUNTIME_DB_USER=base2_api_runtime",
            "-e",
            "WORKSPACE_WORKER_DB_USER=base2_workspace_worker",
            "-e",
            "RUNTIME_WORKER_DB_USER=base2_runtime_worker",
            "-e",
            "EMAIL_WORKER_DB_USER=base2_email_worker",
            "-e",
            "DATA_RIGHTS_WORKER_DB_USER=base2_data_rights_worker",
            "--entrypoint",
            "python",
            django_image,
            "manage.py",
            "migrate",
            "sitecontent",
        ]
        mixed_check = common + [
            "--read-only",
            "--tmpfs",
            "/tmp:rw,noexec,nosuid,size=64m",
            "-v",
            f"{root}:/workspace:ro",
            "-w",
            "/workspace",
            "-e",
            "PYTHONPATH=/workspace",
            "-e",
            "DB_HOST=127.0.0.1",
            "-e",
            "DB_PORT=5432",
            "-e",
            "DB_NAME=base2",
            "-e",
            "DB_USER=base2",
            "-e",
            f"DB_PASSWORD={owner_password}",
            "--entrypoint",
            "python",
            api_image,
            "scripts/python/run_mixed_version_postgres_checks.py",
        ]
        run(django_migration + ["0025", "--noinput"], stdout=subprocess.DEVNULL)
        run(mixed_check + ["old"])
        run(django_migration + ["0026", "--noinput"], stdout=subprocess.DEVNULL)
        run(mixed_check + ["new"])
        run_idempotent_native_safe(
            common
            + [
                "--read-only",
                "--tmpfs",
                "/tmp:rw,noexec,nosuid,size=64m",
                "-v",
                f"{root}:/workspace:ro",
                "-w",
                "/workspace/django",
                "-e",
                "PYTHONPATH=/workspace/django",
                "-e",
                "PYTHONHASHSEED=0",
                "-e",
                "PYTHONMALLOC=malloc",
                "-e",
                "DJANGO_SETTINGS_MODULE=project.settings.base",
                "-e",
                "DB_HOST=127.0.0.1",
                "-e",
                "DB_PORT=5432",
                "-e",
                "DB_NAME=base2",
                "-e",
                "DB_USER=base2",
                "-e",
                f"DB_PASSWORD={owner_password}",
                "-e",
                "WORKSPACE_DB_USER=base2_workspace_runtime",
                "-e",
                "API_RUNTIME_DB_USER=base2_api_runtime",
                "-e",
                "WORKSPACE_WORKER_DB_USER=base2_workspace_worker",
                "-e",
                "RUNTIME_WORKER_DB_USER=base2_runtime_worker",
                "-e",
                "EMAIL_WORKER_DB_USER=base2_email_worker",
                "-e",
                "DATA_RIGHTS_WORKER_DB_USER=base2_data_rights_worker",
                "--entrypoint",
                "python",
                django_image,
                "manage.py",
                "migrate",
                "sitecontent",
                "0035",
                "--noinput",
            ],
            stdout=subprocess.DEVNULL,
        )
        run(
            common
            + [
                "--read-only",
                "--tmpfs",
                "/tmp:rw,noexec,nosuid,size=64m",
                "-v",
                f"{root}:/workspace:ro",
                "-w",
                "/workspace",
                "-e",
                "PYTHONPATH=/workspace",
                "-e",
                "DB_HOST=127.0.0.1",
                "-e",
                "DB_PORT=5432",
                "-e",
                "DB_NAME=base2",
                "-e",
                "DB_USER=base2",
                "-e",
                f"DB_PASSWORD={owner_password}",
                "-e",
                "WORKSPACE_DB_USER=base2_workspace_runtime",
                "-e",
                f"WORKSPACE_DB_PASSWORD={runtime_password}",
                "-e",
                "API_RUNTIME_DB_USER=base2_api_runtime",
                "-e",
                f"API_RUNTIME_DB_PASSWORD={api_runtime_password}",
                "-e",
                "WORKSPACE_WORKER_DB_USER=base2_workspace_worker",
                "-e",
                f"WORKSPACE_WORKER_DB_PASSWORD={worker_password}",
                "-e",
                "RUNTIME_WORKER_DB_USER=base2_runtime_worker",
                "-e",
                f"RUNTIME_WORKER_DB_PASSWORD={runtime_worker_password}",
                "-e",
                "EMAIL_WORKER_DB_USER=base2_email_worker",
                "-e",
                f"EMAIL_WORKER_DB_PASSWORD={email_worker_password}",
                "-e",
                "DATA_RIGHTS_WORKER_DB_USER=base2_data_rights_worker",
                "-e",
                f"DATA_RIGHTS_WORKER_DB_PASSWORD={data_rights_worker_password}",
                "--entrypoint",
                "python",
                api_image,
                "scripts/python/run_workspace_postgres_checks.py",
            ]
        )
        django_migration = common + [
            "--read-only",
            "--tmpfs",
            "/tmp:rw,noexec,nosuid,size=64m",
            "-v",
            f"{root}:/workspace:ro",
            "-w",
            "/workspace/django",
            "-e",
            "PYTHONPATH=/workspace",
            "-e",
            "DJANGO_SETTINGS_MODULE=project.settings.base",
            "-e",
            "DB_HOST=127.0.0.1",
            "-e",
            "DB_PORT=5432",
            "-e",
            "DB_NAME=base2",
            "-e",
            "DB_USER=base2",
            "-e",
            f"DB_PASSWORD={owner_password}",
            "-e",
            "WORKSPACE_DB_USER=base2_workspace_runtime",
            "-e",
            "API_RUNTIME_DB_USER=base2_api_runtime",
            "-e",
            "WORKSPACE_WORKER_DB_USER=base2_workspace_worker",
            "-e",
            "RUNTIME_WORKER_DB_USER=base2_runtime_worker",
            "-e",
            "EMAIL_WORKER_DB_USER=base2_email_worker",
            "-e",
            "DATA_RIGHTS_WORKER_DB_USER=base2_data_rights_worker",
            "--entrypoint",
            "python",
            django_image,
            "manage.py",
            "migrate",
            "sitecontent",
        ]
        role_check = common + [
            "--read-only",
            "--tmpfs",
            "/tmp:rw,noexec,nosuid,size=64m",
            "-v",
            f"{root}:/workspace:ro",
            "-w",
            "/workspace",
            "-e",
            "PYTHONPATH=/workspace",
            "-e",
            "DB_HOST=127.0.0.1",
            "-e",
            "DB_PORT=5432",
            "-e",
            "DB_NAME=base2",
            "-e",
            "DB_USER=base2",
            "-e",
            f"DB_PASSWORD={owner_password}",
            "-e",
            "WORKSPACE_DB_USER=base2_workspace_runtime",
            "-e",
            "API_RUNTIME_DB_USER=base2_api_runtime",
            "-e",
            "WORKSPACE_WORKER_DB_USER=base2_workspace_worker",
            "-e",
            "RUNTIME_WORKER_DB_USER=base2_runtime_worker",
            "-e",
            "EMAIL_WORKER_DB_USER=base2_email_worker",
            "-e",
            "DATA_RIGHTS_WORKER_DB_USER=base2_data_rights_worker",
            "--entrypoint",
            "python",
            api_image,
            "scripts/python/run_workspace_role_migration_checks.py",
        ]
        run_idempotent_native_safe(
            django_migration + ["0031", "--noinput"], stdout=subprocess.DEVNULL
        )
        run(role_check + ["api-reversed"])
        run_idempotent_native_safe(
            django_migration + ["0032", "--noinput"], stdout=subprocess.DEVNULL
        )
        run_idempotent_native_safe(
            django_migration + ["0033", "--noinput"], stdout=subprocess.DEVNULL
        )
        run(role_check + ["api-forward"])
        run_idempotent_native_safe(
            django_migration + ["0009", "--noinput"], stdout=subprocess.DEVNULL
        )
        run(role_check + ["reversed"])
        run_idempotent_native_safe(
            django_migration + ["0010", "--noinput"], stdout=subprocess.DEVNULL
        )
        run(role_check + ["forward"])
        media_check = common + [
            "--read-only",
            "--tmpfs",
            "/tmp:rw,noexec,nosuid,size=64m",
            "-v",
            f"{root}:/workspace:ro",
            "-w",
            "/workspace",
            "-e",
            "PYTHONPATH=/workspace",
            "-e",
            "DB_HOST=127.0.0.1",
            "-e",
            "DB_PORT=5432",
            "-e",
            "DB_NAME=base2",
            "-e",
            "DB_USER=base2",
            "-e",
            f"DB_PASSWORD={owner_password}",
            "-e",
            "WORKSPACE_DB_USER=base2_workspace_runtime",
            "-e",
            f"WORKSPACE_DB_PASSWORD={runtime_password}",
            "-e",
            "API_RUNTIME_DB_USER=base2_api_runtime",
            "-e",
            f"API_RUNTIME_DB_PASSWORD={api_runtime_password}",
            "-e",
            "WORKSPACE_WORKER_DB_USER=base2_workspace_worker",
            "-e",
            f"WORKSPACE_WORKER_DB_PASSWORD={worker_password}",
            "-e",
            "RUNTIME_WORKER_DB_USER=base2_runtime_worker",
            "-e",
            f"RUNTIME_WORKER_DB_PASSWORD={runtime_worker_password}",
            "-e",
            "EMAIL_WORKER_DB_USER=base2_email_worker",
            "-e",
            f"EMAIL_WORKER_DB_PASSWORD={email_worker_password}",
            "-e",
            "DATA_RIGHTS_WORKER_DB_USER=base2_data_rights_worker",
            "-e",
            f"DATA_RIGHTS_WORKER_DB_PASSWORD={data_rights_worker_password}",
            "--entrypoint",
            "python",
            api_image,
            "scripts/python/run_media_postgres_checks.py",
        ]
        run_idempotent_native_safe(
            django_migration + ["0017", "--noinput"], stdout=subprocess.DEVNULL
        )
        run(media_check + ["forward"])
        run_idempotent_native_safe(
            django_migration + ["0010", "--noinput"], stdout=subprocess.DEVNULL
        )
        run(media_check + ["reversed"])
        run_idempotent_native_safe(
            django_migration + ["0017", "--noinput"], stdout=subprocess.DEVNULL
        )
        run(media_check + ["forward"])
        # Same owned disposable database, current read-only source, no host ports.
        # Never target the operator's persistent local stack for recovery writes.
        # The preceding rollback drills intentionally stop at migration 0017;
        # runtime API journeys require the current enqueue/least-privilege schema.
        run_idempotent_native_safe(django_migration + ["--noinput"], stdout=subprocess.DEVNULL)
        # Exact-source Feature124 tests execute only AFTER canonical current Django
        # migrations and API adapters, using actual separate request/worker roles.
        run(api_migration, stdout=subprocess.DEVNULL)
        policy_check = media_check[:-1] + [
            "-m",
            "pytest",
            "-c",
            "api/pytest.ini",
            "-o",
            "addopts=",
            "-p",
            "no:cacheprovider",
            "-m",
            "integration",
            "api/tests/test_settings_postgres.py",
            "api/tests/test_workspace_policy_postgres.py",
            "api/tests/test_workspace_type_keys_postgres.py",
            "api/tests/test_public_pack_search_postgres.py",
            "api/tests/test_content_public_authoring_postgres.py",
            "api/tests/test_workspace_review_notifications_postgres.py",
            "api/tests/test_workspace_review_history_postgres.py",
            "api/tests/test_media_policy_concurrency_postgres.py",
            "api/tests/test_workspace_retention_assets_postgres.py",
        ]
        policy_check[3:3] = ["-e", "WORKSPACE_POLICY_DISPOSABLE=1"]
        if coverage_run is None:
            run(policy_check)
        else:
            # /workspace remains read-only, and the coverage database stays in
            # the container's isolated tmpfs. Pytest output stays on stderr.
            entry = policy_check.index("--entrypoint")
            if policy_check[entry + 1:entry + 5] != ["python", api_image, "-m", "pytest"]:
                raise RuntimeError("workspace_native_coverage_command_invalid")
            pytest_args = policy_check[entry + 5:]
            script = (
                'set -eu; export COVERAGE_FILE=/tmp/.coverage.workspace-native; '
                'python -m coverage run --rcfile=/dev/null --source=api -m pytest "$@" >&2; '
                'python -m coverage json --rcfile=/dev/null -q -o /tmp/workspace-coverage.json; '
                'cat /tmp/workspace-coverage.json'
            )
            coverage = run(
                policy_check[:entry] + ["--entrypoint", "sh", api_image, "-ec", script, "workspace-coverage", *pytest_args],
                stdout=subprocess.PIPE,
                text=True,
            ).stdout
            save_report(root, coverage_run, coverage, [arg for arg in pytest_args if arg.startswith("api/tests/")])
        journey_check = api_migration[:-2] + [
            "scripts/python/run_recovery_journey_postgres_checks.py"
        ]
        journey_check = [
            "DB_USER=base2_api_runtime"
            if value == "DB_USER=base2"
            else f"DB_PASSWORD={api_runtime_password}"
            if value == f"DB_PASSWORD={owner_password}"
            else value
            for value in journey_check
        ]
        # Resolve an already installed image to immutable content; no pull or
        # shared Redis database, no host port, no bypass of the real limiter.
        redis_image = run(
            ["docker", "image", "inspect", "redis:7.2-alpine", "--format", "{{.Id}}"],
            capture_output=True,
            text=True,
        ).stdout.strip()
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", redis_image):
            raise RuntimeError("invalid_local_redis_image")
        run(
            common[:2]
            + [
                "--detach",
                "--rm",
                "--name",
                redis_name,
                "--network",
                f"container:{name}",
                "--read-only",
                "--tmpfs",
                "/data:rw,noexec,nosuid,size=16m",
                redis_image,
                "redis-server",
                "--bind",
                "127.0.0.1",
                "--save",
                "",
                "--appendonly",
                "no",
            ],
            stdout=subprocess.DEVNULL,
        )
        redis_started = True
        for _ in range(40):
            ready = subprocess.run(
                ["docker", "exec", redis_name, "redis-cli", "ping"], capture_output=True
            )
            if ready.returncode == 0 and ready.stdout.strip() == b"PONG":
                break
            time.sleep(0.25)
        else:
            raise RuntimeError("journey_redis_not_ready")
        journey_check[3:3] = [
            "-e",
            "BASE2_DISPOSABLE_JOURNEY=1",
            "-e",
            "FRONTEND_URL=https://example.test",
            "-e",
            "CELERY_BROKER_URL=redis://127.0.0.1:6379/0",
            "-e",
            f"JWT_SECRET={secrets.token_urlsafe(48)}",
            "-e",
            f"JOURNEY_OUTBOX_READ_PASSWORD={owner_password}",
        ]
        run(journey_check)
        # Exercise outbox health with the restricted API role for enqueue and
        # the dedicated worker role for observation, on this disposable DB.
        email_check = journey_check[:-1] + [
            "-m",
            "pytest",
            "-q",
            "-o",
            "addopts=",
            "-p",
            "no:cacheprovider",
            "api/tests/test_email_outbox.py",
            "api/tests/test_preview_media_fixture_integration.py",
            "api/tests/test_google_challenge_integration.py",
        ]
        email_check[3:3] = [
            "-e",
            "SITE_PROFILE=base2-obsidian",
            "-e",
            "EMAIL_WORKER_DB_USER=base2_email_worker",
            "-e",
            f"EMAIL_WORKER_DB_PASSWORD={email_worker_password}",
        ]
        run(email_check)
    finally:
        cleanup_containers(
            ([redis_name] if redis_started else []) + ([name] if started else []),
            primary_failure=sys.exc_info()[0] is not None,
        )

    if coverage_run is not None:
        if __package__:
            from .feature126_native_coverage import native_feature126_report
        else:
            from feature126_native_coverage import native_feature126_report
        native_feature126_report(root, POSTGRES_IMAGE, coverage_run)


if __name__ == "__main__":
    main()
