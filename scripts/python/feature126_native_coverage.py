"""Exact-source, private-loopback PostgreSQL acceptance for Feature 126 coverage."""

from __future__ import annotations

import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from contextlib import closing
from pathlib import Path

from psycopg2 import Error, connect, sql

if __package__:
    from .workspace_native_coverage import project_files, read_report, save_report
else:
    from workspace_native_coverage import project_files, read_report, save_report


_CASES = {
    "release": {
        "api/tests/test_lifecycle_release_postgres.py": (
            "test_native_release_rollback_race_and_tenant_isolation",
        ),
        "api/tests/test_site_release_local_app_postgres.py": (
            "test_native_loopback_admission_activate_and_rollback",
        ),
    },
    "owner": {
        "api/tests/test_site_wizard_postgres.py": (
            "test_concurrent_replay_same_tenant_is_idempotent_and_cancel_is_versioned",
            "test_row_security_rejects_missing_actor_and_role_cannot_forge_runner_result",
            "test_restricted_dispatch_claim_respects_membership_and_rechecks_before_finish",
            "test_local_bearer_request_dispatches_real_child_and_reports_receipt",
            "test_native_release_admission_reads_only_active_membership_in_bound_site",
        ),
        "api/tests/test_owner_site_health_sources.py": (
            "test_native_m2_schema_returns_redacted_current_and_stale_states",
        ),
        "api/tests/test_owner_site_health_repository.py": (
            "test_native_write_cadence_retention_and_rls",
        ),
        "api/tests/test_site_health_local_cli.py": (
            "test_local_wrapper_native_exact_profile_owner_release_and_prune",
        ),
    },
    "seo": {
        "api/tests/test_site_lifecycle_seo_draft_postgres.py": (
            "SeoDraftPostgresTests::test_1_authority_hides_non_owner_cross_site_and_disabled_records",
            "SeoDraftPostgresTests::test_2_persisted_changes_validate_shared_canonical_rules_and_compare_versions",
            "SeoDraftPostgresTests::test_3_concurrent_writers_and_candidate_capture",
            "SeoDraftPostgresTests::test_4_native_database_grants_forbid_discovery_and_opt_in_changes",
            "SeoDraftPostgresTests::test_5_cookie_csrf_and_body_bounds",
            "SeoDraftPostgresTests::test_6_native_audit_and_revoked_owner",
        ),
    },
}
_ROLE_NAMES = {
    "API_RUNTIME_DB": "health_api",
    "WORKSPACE_DB": "health_workspace",
    "WORKSPACE_WORKER_DB": "workspace_worker",
    "RUNTIME_WORKER_DB": "runtime_worker",
    "EMAIL_WORKER_DB": "email_worker",
    "DATA_RIGHTS_WORKER_DB": "data_rights_worker",
}
_PORT_LINE = re.compile(r"127\.0\.0\.1:([1-9][0-9]{0,4})\n?\Z")
_SHA = re.compile(r"[0-9a-f]{40}\Z")
_IMAGE = re.compile(r"mirror\.gcr\.io/library/postgres@sha256:[0-9a-f]{64}\Z")


def checked(command, stage, *, root, env, body=None, timeout=60):
    try:
        result = subprocess.run(
            command, cwd=root, env=env, input=body, text=True,
            capture_output=True, check=False, timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise RuntimeError(f"feature126_{stage}_unavailable") from None
    if result.returncode != 0:
        # First failure type only; process streams and fixture connection data
        # never enter public CI evidence.
        error = next((line for line in result.stderr.splitlines()
                      if re.fullmatch(r"(?:[a-z_]+\.){0,3}[A-Z][A-Za-z]+Error:.*", line)), "")
        if error:
            print(f"Feature126 {stage}: {error.partition(':')[0]}", file=sys.stderr, flush=True)
        raise RuntimeError(f"feature126_{stage}_exit_{result.returncode}")
    return result.stdout


def port_from_docker(value):
    match = _PORT_LINE.fullmatch(value)
    if not match or not 1 <= int(match[1]) <= 65535:
        raise RuntimeError("feature126_port_not_private_loopback")
    return int(match[1])


def validate_results(report, lane):
    if report.stat().st_size > 1_000_000:
        raise RuntimeError("feature126_test_receipt_too_large")
    parsed = ET.fromstring(report.read_text(encoding="utf-8"))
    expected = set()
    for path, names in _CASES[lane].items():
        module = path.removeprefix("api/").removesuffix(".py").replace("/", ".")
        for node in names:
            family, sep, name = node.rpartition("::")
            expected.add((f"{module}.{family}" if sep else module, name))
    rows = parsed.findall(".//testcase")
    seen = {(r.get("classname"), r.get("name")) for r in rows}
    if seen != expected or len(seen) != len(rows):
        raise RuntimeError(f"feature126_{lane}_test_receipt_scope_invalid")
    bad = [(r.get("classname"), r.get("name")) for r in rows if any(
        r.find(tag) is not None for tag in ("skipped", "error", "failure")
    )]
    if bad:
        print(f"Feature126 {lane}: failed or skipped allowlisted tests: {bad}", flush=True)
        raise RuntimeError(f"feature126_{lane}_test_receipt_non_green")
    return len(seen)


def combine_line_reports(reports):
    covered, unexecuted = {}, {}
    for report in reports:
        for name, counts in project_files(report["files"]).items():
            covered.setdefault(name, set()).update(counts["executed_lines"])
            unexecuted.setdefault(name, set()).update(counts["missing_lines"])
    return {"files": {
        name: {"executed_lines": sorted(hit),
               "missing_lines": sorted(unexecuted[name] - hit)}
        for name, hit in covered.items()
    }}


def make_environment():
    # Do not inherit any live DB, provider or cloud credentials into fixture tests.
    env = {key: os.environ[key] for key in (
        "PATH", "LANG", "HOME", "TERM", "DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_CONFIG",
    ) if key in os.environ}
    # The acceptance is hosted on a local Unix-socket Docker engine only.
    if env.get("DOCKER_HOST", "unix:///var/run/docker.sock") != "unix:///var/run/docker.sock":
        raise RuntimeError("feature126_requires_local_docker")
    if env.get("DOCKER_CONTEXT", "default") != "default":
        raise RuntimeError("feature126_requires_local_docker")
    env.update(
        ENV="test", DB_HOST="127.0.0.1", DB_NAME="seo_test", DB_USER="fixture_admin",
        DB_PASSWORD=secrets.token_hex(24), POSTGRES_DB="seo_test", POSTGRES_USER="fixture_admin",
        JWT_SECRET=secrets.token_hex(48), BASE2_WIZARD_TEST_DB="1", PYTHONDONTWRITEBYTECODE="1",
        SITE_WIZARD_WORKER_DB_USER="wizard_worker", BASE2_LOCAL_HEALTH_WRITER_ROLE="health_writer",
        BASE2_LOCAL_HEALTH_WRITER_PASSWORD=secrets.token_hex(24),
    )
    env["POSTGRES_PASSWORD"] = env["DB_PASSWORD"]
    for prefix, name in _ROLE_NAMES.items():
        env[f"{prefix}_USER"] = name
        env[f"{prefix}_PASSWORD"] = secrets.token_hex(24)
    return env


def native_feature126_report(root, image, run_id):
    if not _IMAGE.fullmatch(image):
        raise RuntimeError("feature126_unpinned_container_image")
    env = make_environment()
    source = checked(["git", "rev-parse", "HEAD"], "source", root=root, env=env).strip()
    if not _SHA.fullmatch(source):
        raise RuntimeError("feature126_source_identity_invalid")
    name = f"base2-126-coverage-{os.getpid()}-{secrets.token_hex(5)}"
    with tempfile.TemporaryDirectory(prefix="base2-126-coverage-") as d:
        receipt = Path(d)
        container = checked([
            "docker", "run", "--detach", "--rm", "--pull=never", "--name", name,
            "--label", "base2.owner=feature126-native-coverage", "--publish", "127.0.0.1::5432",
            "-e", "POSTGRES_USER", "-e", "POSTGRES_PASSWORD", "-e", "POSTGRES_DB", image,
        ], "start", root=root, env=env).strip()
        if not re.fullmatch(r"[0-9a-f]{64}", container):
            raise RuntimeError("feature126_container_identity_invalid")
        try:
            port = port_from_docker(checked(
                ["docker", "port", container, "5432/tcp"], "port", root=root, env=env,
            ))
            env["DB_PORT"] = str(port)
            owner_dsn = (
                f"postgresql://{env['DB_USER']}:{env['DB_PASSWORD']}@127.0.0.1:{port}/seo_test"
            )
            for _ in range(45):
                try:
                    with closing(connect(owner_dsn, connect_timeout=1)):
                        break
                except Error:
                    time.sleep(0.25)
            else:
                raise RuntimeError("feature126_postgres_not_ready")
            keys = ["POSTGRES_DB", "POSTGRES_USER", "POSTGRES_PASSWORD", "DB_HOST"]
            keys.extend(f"{p}_{s}" for p in _ROLE_NAMES for s in ("USER", "PASSWORD"))
            options = [part for key in keys for part in ("-e", key)]
            checked(
                ["docker", "exec", "-i", *options, container, "/bin/sh", "-s"],
                "roles", root=root, env=env,
                body=(root / "postgres/bootstrap-workspace-role.sh").read_text(),
            )
            worker_secret = secrets.token_hex(24)
            with closing(connect(owner_dsn)) as connection, connection, connection.cursor() as cursor:
                for role, password in (
                    ("wizard_worker", worker_secret),
                    ("health_writer", env["BASE2_LOCAL_HEALTH_WRITER_PASSWORD"]),
                ):
                    cursor.execute(
                        sql.SQL("CREATE ROLE {} LOGIN PASSWORD {} NOSUPERUSER NOCREATEDB "
                                "NOCREATEROLE NOINHERIT NOBYPASSRLS").format(
                            sql.Identifier(role), sql.Literal(password)),
                    )
            env.update(
                BASE2_WIZARD_WORKER_TEST_DSN=(
                    f"host=127.0.0.1 port={port} dbname=seo_test user=wizard_worker "
                    f"password={worker_secret}"
                ),
                BASE2_WIZARD_NATIVE_SOURCE_COMMIT=source,
                BASE2_RELEASE_TEST_DSN=owner_dsn, BASE2_HEALTH_TEST_DSN=owner_dsn,
                BASE2_HEALTH_RELEASE_TEST_DSN=owner_dsn, BASE2_HEALTH_CLI_TEST_DSN=owner_dsn,
                COVERAGE_CORE="ctrace",
            )
            python_django = str(root / ".venv-django/bin/python")
            checked([sys.executable, "-m", "api.scripts.migrate"], "api_migrate", root=root, env=env)
            checked(
                [python_django, "django/manage.py", "migrate", "--noinput"], "django_migrate",
                root=root, env={**env, "DJANGO_SETTINGS_MODULE": "project.settings.base",
                                "PYTHONPATH": f"{root / 'django'}:{root}"},
                timeout=110,
            )
            checked([sys.executable, "-m", "api.scripts.migrate"], "api_verify", root=root, env=env)
            reports = [read_report(root, run_id)]
            ids = []
            for lane, fixtures in _CASES.items():
                current = {**env, "COVERAGE_FILE": str(receipt / f".coverage.{lane}")}
                if lane == "seo":
                    current["BASE2_SEO_TEST_ADMIN_DSN"] = owner_dsn
                    current["DATABASE_URL"] = (
                        f"postgresql://{env['API_RUNTIME_DB_USER']}:{env['API_RUNTIME_DB_PASSWORD']}"
                        f"@127.0.0.1:{port}/seo_test"
                    )
                nodes = [f"{path}::{node}" for path, names in fixtures.items() for node in names]
                junit = receipt / f"{lane}.xml"
                try:
                    checked([
                        sys.executable, "-m", "coverage", "run", "--rcfile=/dev/null", "--source=api",
                        "-m", "pytest", "-q", "-c", "api/pytest.ini", "-o", "addopts=",
                        "-p", "no:django", "-p", "no:cov", f"--junitxml={junit}", *nodes,
                    ], f"{lane}_pytest", root=root, env=current, timeout=150)
                except RuntimeError:
                    if junit.is_file():
                        validate_results(junit, lane)
                    raise
                passed = validate_results(junit, lane)
                print(f"Feature126 {lane}: {passed} exact native tests passed", flush=True)
                coverage_json = receipt / f"{lane}.json"
                checked([
                    sys.executable, "-m", "coverage", "json", "--rcfile=/dev/null",
                    "-o", str(coverage_json),
                ], f"{lane}_coverage", root=root, env=current)
                reports.append(json.loads(coverage_json.read_text()))
                ids.extend(fixtures)
            # Existing workspace fixtures remain in the original run-bound report.
            save_report(root, run_id, json.dumps(combine_line_reports(reports)), ids)
        finally:
            failed = sys.exc_info()[0] is not None
            try:
                checked(["docker", "rm", "--force", container], "cleanup", root=root, env=env)
            except RuntimeError:
                print("Feature126 disposable database cleanup failed", file=sys.stderr, flush=True)
                if not failed:
                    raise
