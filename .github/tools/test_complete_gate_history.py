"""Checks for the hosted full-history adapter, outside render inputs."""
import json
from pathlib import Path
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("scenario, expected", [
    ("passed", 0), ("gate-failed", 23), ("mutated-history", 1),
    ("preexisting-shallow", 1), ("mismatched-identity", 1),
])
def test_hosted_gate_preserves_verified_git_history_and_exact_verdict(tmp_path, scenario, expected):
    runner = tmp_path / "temp"
    runner.mkdir()
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    subprocess.run(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
         "commit", "-qm", "base", "--allow-empty"], cwd=tmp_path, check=True,
    )
    base = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=tmp_path, text=True).strip()
    subprocess.run(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
         "commit", "-qm", "head", "--allow-empty"], cwd=tmp_path, check=True,
    )
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=tmp_path, text=True).strip()
    event = tmp_path / "original-event.json"
    original = {"pull_request": {
        "number": 9, "title": "Hostile title; $not_shell", "base": {"sha": base},
        "head": {"sha": "0" * 40 if scenario == "mismatched-identity" else head},
    }, "extra": "do not pass to browser reporting"}
    event.write_text(json.dumps(original))
    delegate = tmp_path / "scripts/bash/complete-gate.sh"
    delegate.parent.mkdir(parents=True)
    delegate.write_text(
        'set -eu\n'
        'cp "$GITHUB_EVENT_PATH" projected.json\n'
        + ('printf "%s\\n" "$BASE2_COVERAGE_BASE_SHA" > .git/shallow\n'
           if scenario == "mutated-history" else '')
        + ('exit 23\n' if scenario == "gate-failed" else 'exit 0\n')
    )
    if scenario == "preexisting-shallow":
        (tmp_path / ".git/shallow").write_text(base + "\n")
    entry = tmp_path / "workflow-step.sh"
    entry.write_text("bash scripts/bash/complete-gate.sh\n")
    result = subprocess.run(
        ["bash", str(ROOT / ".github/tools/complete_gate_history.sh"), str(entry)],
        cwd=tmp_path, env={
            "PATH": "/usr/bin:/bin", "HOME": str(tmp_path),
            "RUNNER_TEMP": str(runner), "GITHUB_EVENT_PATH": str(event),
            "BASE2_COVERAGE_BASE_SHA": base,
        }, capture_output=True, text=True, check=False,
    )
    assert result.returncode == expected, result.stdout + result.stderr
    assert json.loads(event.read_text()) == original
    assert list(runner.iterdir()) == []
    projected = tmp_path / "projected.json"
    if scenario in {"preexisting-shallow", "mismatched-identity"}:
        assert not projected.exists()
    else:
        assert json.loads(projected.read_text()) == {"pull_request": {
            "number": 9, "title": original["pull_request"]["title"], "base": {},
        }}
