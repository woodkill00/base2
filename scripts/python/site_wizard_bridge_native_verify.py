"""Opt-in exact-source ledger plus two-preview check for a disposable local host."""

from __future__ import annotations

import argparse
import json
import re
import secrets
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from contextlib import closing
from pathlib import Path

from psycopg2 import Error, connect, sql

from scripts.python import feature126_native_coverage as fixture
from scripts.python.site_wizard_dispatch_preview import Pilot, verify_checkout
from scripts.python.site_wizard_preview import LocalEngine, safe_failure
from scripts.python.site_wizard_runner import ROOT

TESTS = frozenset({
    "test_local_bearer_request_dispatches_real_child_and_reports_receipt",
    "test_native_operator_bridge_keeps_second_preview_after_revoking_first",
})
PG_LOCK = ROOT / "scripts/config/site-wizard-native-images.json"


def verify(commit: str, deps: Path, bases: Path, django_python: Path) -> dict[str, object]:
    verify_checkout(commit)
    pilot = Pilot.read(deps, bases)
    image = json.loads(PG_LOCK.read_text())["images"]["postgres"]
    if pilot.bases["postgres"] != image or not re.fullmatch(r"postgres@sha256:[0-9a-f]{64}", image):
        raise RuntimeError("bridge_exact_postgres_image_required")
    # Check the local socket and >=28 loopback-publishing requirement before startup.
    LocalEngine()
    env = fixture.make_environment()
    name = "base2-wizard-bridge-" + secrets.token_hex(8)
    container = fixture.checked([
        "docker", "run", "--detach", "--rm", "--pull=never", "--name", name,
        "--label", "base2.owner=wizard-bridge-native", "--publish", "127.0.0.1::5432",
        "-e", "POSTGRES_USER", "-e", "POSTGRES_PASSWORD", "-e", "POSTGRES_DB", image,
    ], "bridge_database_start", root=ROOT, env=env).strip()
    if not re.fullmatch(r"[0-9a-f]{64}", container):
        raise RuntimeError("bridge_database_identity_unavailable")
    try:
        port = fixture.port_from_docker(fixture.checked(
            ["docker", "port", container, "5432/tcp"], "bridge_database_port", root=ROOT, env=env,
        ))
        env["DB_PORT"] = str(port)
        owner = {key: env[name] for key, name in (
            ("user", "DB_USER"), ("password", "DB_PASSWORD"), ("dbname", "DB_NAME"),
        )}
        owner.update(host="127.0.0.1", hostaddr="127.0.0.1", port=str(port))
        for _ in range(45):
            try:
                with closing(connect(**owner, connect_timeout=1)):
                    break
            except Error:
                time.sleep(0.25)
        else:
            raise RuntimeError("bridge_database_not_ready")
        names = ["POSTGRES_DB", "POSTGRES_USER", "POSTGRES_PASSWORD", "DB_HOST"]
        names.extend(f"{prefix}_{suffix}" for prefix in fixture._ROLE_NAMES for suffix in ("USER", "PASSWORD"))
        options = [part for key in names for part in ("-e", key)]
        fixture.checked(
            ["docker", "exec", "-i", *options, container, "/bin/sh", "-s"],
            "bridge_fixture_roles", root=ROOT, env=env,
            body=(ROOT / "postgres/bootstrap-workspace-role.sh").read_text(),
        )
        password = secrets.token_hex(24)
        with closing(connect(**owner, connect_timeout=3)) as conn, conn, conn.cursor() as cur:
            for username, value in (
                ("wizard_worker", password), ("health_writer", env["BASE2_LOCAL_HEALTH_WRITER_PASSWORD"]),
            ):
                cur.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {} NOSUPERUSER NOCREATEDB "
                                    "NOCREATEROLE NOINHERIT NOBYPASSRLS").format(
                    sql.Identifier(username), sql.Literal(value),
                ))
        env.update(
            BASE2_WIZARD_WORKER_TEST_DSN=(
                f"host=127.0.0.1 port={port} dbname=seo_test user=wizard_worker password={password}"
            ),
            BASE2_WIZARD_NATIVE_SOURCE_COMMIT=commit,
            BASE2_WIZARD_BRIDGE_NATIVE_DEPS=str(deps.resolve()),
            BASE2_WIZARD_BRIDGE_NATIVE_BASES=str(bases.resolve()),
        )
        # Do not inherit application/service credentials into tests.
        fixture.checked([sys.executable, "-m", "api.scripts.migrate"], "bridge_api_schema", root=ROOT, env=env)
        fixture.checked(
            [str(django_python), "django/manage.py", "migrate", "--noinput"],
            "bridge_django_schema", root=ROOT, env={
                **env, "DJANGO_SETTINGS_MODULE": "project.settings.base",
                "PYTHONPATH": f"{ROOT / 'django'}:{ROOT}",
            }, timeout=110,
        )
        fixture.checked([sys.executable, "-m", "api.scripts.migrate"], "bridge_schema_check", root=ROOT, env=env)
        with tempfile.TemporaryDirectory(prefix="base2-wizard-bridge-receipt-") as temp:
            report = Path(temp) / "junit.xml"
            with_node = [f"api/tests/test_site_wizard_postgres.py::{test}" for test in sorted(TESTS)]
            fixture.checked([
                sys.executable, "-m", "pytest", "-q", "-o", "addopts=", "-p", "no:cacheprovider",
                "-p", "no:django", "-p", "no:cov", f"--junitxml={report}", *with_node,
            ], "bridge_fixtures", root=ROOT, env=env, timeout=1390)
            if not report.is_file() or not 0 < report.stat().st_size <= 100000:
                raise RuntimeError("bridge_test_receipt_unavailable")
            rows = ET.fromstring(report.read_text()).findall(".//testcase")
            if (len(rows) != len(TESTS) or {row.get("name") for row in rows} != TESTS
                    or any(row.find(tag) is not None for row in rows for tag in ("error", "failure", "skipped"))):
                raise RuntimeError("bridge_test_receipt_not_green")
    finally:
        fixture.checked(["docker", "rm", "--force", container], "bridge_database_cleanup", root=ROOT, env=env)
    return {"status": "passed", "scope": "wizard-native-operator-bridge", "source_commit": commit,
            "verified_previews": 2, "revocation_isolated": True, "external_deliveries": 0,
            "native_fixture_count": len(TESTS)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--source-commit")
    parser.add_argument("--node-modules", type=Path)
    parser.add_argument("--pinned-base-images", type=Path)
    parser.add_argument("--django-python", type=Path)
    args = parser.parse_args()
    if not args.run:
        print(json.dumps({"status": "plan_only", "native_resources_created": 0}))
        return 0
    if not all((args.source_commit, args.node_modules, args.pinned_base_images, args.django_python)):
        parser.error("explicit source and disposable test prerequisites are required")
    try:
        result = verify(args.source_commit, args.node_modules, args.pinned_base_images,
                        args.django_python.absolute())
    except RuntimeError as exc:
        print(json.dumps({"status": "failed", "error_code": str(exc)}))
        return 2
    except (ValueError, OSError, Error, ET.ParseError) as exc:
        print(json.dumps({"status": "failed", **safe_failure(exc)}))
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
