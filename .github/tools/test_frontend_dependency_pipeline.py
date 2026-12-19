"""Exercise the actual locked npm invocation and evidence shell, without npm or network."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
LANES = (("ci-complete-gate.yml", "complete-gate"),
         ("release-process-contract.yml", "required-complete-execution"))


def lane(path, job):
    data = yaml.safe_load((ROOT / ".github/workflows" / path).read_text())
    return data["jobs"][job]["steps"]


def actual_lines(steps):
    deps = next(s["run"] for s in steps if s.get("id") == "dependencies")
    assert deps.count("npm ci --prefix react-app --legacy-peer-deps") == 1
    start = deps.index('(\n  npm_scratch="')
    end = deps.index('\n)\nnpm ci --prefix e2e', start)
    return deps[start:end + 3]


@pytest.mark.parametrize("path,job", LANES)
@pytest.mark.parametrize("npm_exit,broken,expected", [
    (0, "", 0), (37, "", 37),
    (37, "--capture", 37), (0, "--capture", 2),
    (37, "--finalize", 37), (0, "--finalize", 86),
])
def test_exact_install_outcome_and_no_raw_evidence(tmp_path, path, job, npm_exit, broken, expected):
    stub = tmp_path / "npm"
    stub.write_text("#!/bin/bash\nset -e\n"
                    "printf '%s\\n' \"$*\" >> \"$NPM_INVOCATIONS\"\n"
                    "[[ \"$*\" == 'ci --prefix react-app --legacy-peer-deps' ]] || exit 97\n"
                    "printf 'npm error code ERESOLVE\\nunable to resolve dependency tree: PRIVATE_SYNTHETIC\\n' >&2\n"
                    "printf 'npm error code SECRET_SYNTHETIC_VALUE\\n' >&2\n"
                    "if [[ \"$TEST_BREAK\" == --capture ]]; then /usr/bin/head -c 524288 /dev/zero; fi\n"
                    "exit \"$NPM_TEST_EXIT\"\n")
    stub.chmod(0o700)
    python = tmp_path / "python3"
    python.write_text("#!/bin/bash\n"
                      "if [[ -n \"$TEST_BREAK\" && \"$2\" == \"$TEST_BREAK\" ]]; then\n"
                      "  exit 86\n"
                      "fi\n"
                      "exec \"$ACTUAL_PYTHON\" \"$@\"\n")
    python.chmod(0o700)
    run_temp = tmp_path / "runner-temp"
    run_temp.mkdir()
    invocations = tmp_path / "invocations"
    env = {**os.environ, "PATH": str(tmp_path) + os.pathsep + os.defpath,
           "RUNNER_TEMP": str(run_temp), "NPM_INVOCATIONS": str(invocations),
           "NPM_TEST_EXIT": str(npm_exit), "TEST_BREAK": broken,
           "ACTUAL_PYTHON": sys.executable}
    result = subprocess.run(["bash", "-e", "-o", "pipefail", "-c", actual_lines(lane(path, job))],
                            cwd=ROOT, env=env, capture_output=True, text=True, timeout=10)
    assert result.returncode == expected, result.stdout + result.stderr
    assert invocations.read_text().splitlines() == ["ci --prefix react-app --legacy-peer-deps"]
    assert not list(run_temp.glob("base2-frontend-npm.*"))
    logs = result.stdout + result.stderr
    assert "PRIVATE_SYNTHETIC" not in logs and "SECRET_SYNTHETIC_VALUE" not in logs
    receipt = run_temp / "complete-gate-evidence/frontend-npm.json"
    if broken == "--finalize":
        assert not receipt.exists()
        assert f"preserved npm exit {npm_exit}" in logs
        return
    row = json.loads(receipt.read_text())
    assert row["exit"] == npm_exit and "SYNTHETIC" not in receipt.read_text()
    if broken == "--capture":
        assert row["reason"] == "npm-diagnostics-unavailable"
    elif npm_exit:
        assert row["reason"] == "dependency-resolution-conflict"
        assert row["npmCodes"] == ["ERESOLVE", "UNKNOWN_NPM_ERROR_CODE"]
    else:
        assert row["outcome"] == "passed" and not row["npmCodes"]
    summary = next(s["run"] for s in lane(path, job) if 'id' not in s and
                   "npm_summary_status=0" in s.get("run", ""))
    env["GITHUB_STEP_SUMMARY"] = str(tmp_path / "step-summary")
    env.update(DEPENDENCIES="failure" if npm_exit or broken else "success", GATE="skipped")
    rendered = subprocess.run(["bash", "-e", "-c", summary], cwd=ROOT, env=env,
                              capture_output=True, text=True, timeout=10)
    assert rendered.returncode == 0, rendered.stdout + rendered.stderr
    safe = (run_temp / "complete-gate-evidence/stages.md").read_text()
    assert f"npm exit {npm_exit}" in safe and "SYNTHETIC" not in safe
    receipt.write_text('{"reason":"PRIVATE_SYNTHETIC"}')
    rejected = subprocess.run(["bash", "-e", "-c", summary], cwd=ROOT, env=env,
                              capture_output=True, text=True, timeout=10)
    assert rejected.returncode == 2
    safe = (run_temp / "complete-gate-evidence/stages.md").read_text()
    assert "invalid sanitized receipt" in safe and "SYNTHETIC" not in safe
