#!/usr/bin/env python3
"""Run cheap, exact-source checks before asking CI to start expensive builds."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from scripts.python.release_process_evidence import identity, run_stage  # noqa: E402

STEPS = ("production-readiness-contract", "django-unit-migration-smoke")
CONTRACT = ["python3", "-m", "unittest", "scripts.tests.test_production_readiness_contract"]
LOCAL_RUN_ID = time.time_ns()


def git(*args):
    result = subprocess.run(["git", "-C", str(ROOT), *args], text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=15)
    if result.returncode:
        raise ValueError("source-identity-unavailable")
    return result.stdout.strip()


def source(head, base):
    tree = git("rev-parse", "HEAD^{tree}")
    run = int(os.environ.get("GITHUB_RUN_ID", LOCAL_RUN_ID))
    attempt = int(os.environ.get("GITHUB_RUN_ATTEMPT", "1"))
    binding = identity(head, tree, run, attempt)
    identity(base, tree, run, attempt)
    if git("rev-parse", "HEAD") != head or git("status", "--porcelain", "--untracked-files=all"):
        raise ValueError("source-dirty-or-head-mismatch")
    if git("merge-base", base, head) != base:
        raise ValueError("base-not-in-candidate-history")
    return binding


def contract():
    manifest = json.loads((ROOT / "scripts/config/complete-gate-v1.json").read_bytes())
    rows = [r for r in manifest["checks"] if r["id"] == STEPS[0]]
    if (len(rows) != 1 or rows[0]["command"] != CONTRACT or rows[0]["required"] is not True
        or type(rows[0].get("timeoutSeconds")) is not int or not 0 < rows[0]["timeoutSeconds"] <= 60
    ):
        raise ValueError("official-contract-command-drift")
    return rows[0]["timeoutSeconds"]


def django_argv(interpreter, tmp):
    return [str(interpreter), "-m", "pytest", "-q", "--tb=short", "-ra", "-m", "not integration",
            "--cov=project", "--cov-report=xml:" + str(tmp / "coverage.xml"), "--cov-report=term",
            "--cov-fail-under=60", "-c", "pytest.ini", ".", "--junitxml=" + str(tmp / "django.xml")]


def execute(checks, binding, base, tmp, django):
    outcomes = []
    original_env, original_cwd = dict(os.environ), Path.cwd()
    try:
        for name in checks:
            if source(binding["source"], base) != binding:
                raise ValueError("source-changed")
            os.environ.clear()
            os.environ.update({k: original_env[k] for k in ("PATH", "LANG", "LC_ALL", "CI")
                               if k in original_env})
            os.environ.update(HOME=str(tmp), PYTHONDONTWRITEBYTECODE="1", PYTHONHASHSEED="0")
            if name == STEPS[0]:
                os.chdir(ROOT)
                outcomes.append(run_stage(binding, name, name, CONTRACT, contract()))
            else:
                os.chdir(ROOT / "django")
                os.environ.update(DJANGO_SETTINGS_MODULE="project.settings.test", DB_HOST="localhost",
                                  DB_PORT="5432", DB_NAME="mydatabase", DB_USER="myuser", DB_PASSWORD="mypassword",
                                  COVERAGE_FILE=str(tmp / ".coverage"), PYTEST_ADDOPTS="-p no:cacheprovider")
                outcomes.append(run_stage(binding, name, name, django_argv(django, tmp), 150))
            os.environ.clear()
            os.environ.update(original_env)
    finally:
        os.environ.clear()
        os.environ.update(original_env)
        os.chdir(original_cwd)
    return outcomes

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--head", required=True, help="full expected commit SHA")
    p.add_argument("--base", required=True, help="full expected ancestor commit SHA")
    p.add_argument("--check", action="append", choices=STEPS)
    p.add_argument("--django-python", type=Path, default=Path(sys.executable))
    a = p.parse_args()
    django = a.django_python.absolute()
    checks = a.check or list(STEPS)
    try:
        if len(set(checks)) != len(checks):
            raise ValueError("duplicate-preflight-check")
        first = source(a.head, a.base)
        with tempfile.TemporaryDirectory(prefix="base2-cheap-preflight-") as d:
            outcomes = execute(checks, first, a.base, Path(d), django)
        if source(a.head, a.base) != first:
            raise ValueError("source-changed")
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError) as exc:
        safe = str(exc) if type(exc) is ValueError and str(exc) in {
            "source-identity-unavailable", "source-dirty-or-head-mismatch",
            "base-not-in-candidate-history", "official-contract-command-drift",
            "duplicate-preflight-check", "source-changed",
        } else "invalid-or-unavailable-preflight"
        print(json.dumps({"label": "advisory-not-a-release-verdict", "state": "blocked", "reason": safe}))
        return 1
    passed = len(outcomes) == len(checks) and all(row["state"] == "passed" for row in outcomes)
    print(json.dumps({"label": "advisory-not-a-release-verdict", "source": first,
                      "base": a.base, "state": "passed" if passed else "blocked",
                      "checks": outcomes}, sort_keys=True))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
