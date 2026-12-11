import hashlib
import importlib.util
import json
from pathlib import Path
import sys

import pytest

from scripts.python.complete_gate_public_evidence import project as gate_project
from scripts.python.run_complete_gate import run_gate

spec = importlib.util.spec_from_file_location(
    "complete_gate_first_attempt", Path(__file__).with_name("complete_gate_first_attempt.py"),
)
sidecar = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sidecar)

BINDING = {
    "headCommit": "a" * 40, "baseCommit": "b" * 40, "sourceTree": "c" * 40,
    "githubRunId": "1234567890", "githubRunAttempt": 2,
}
PRIVATE = "fixture-only-private-text"


def fixture(tmp_path, code: str):
    manifest_path = tmp_path / "scripts/config/complete-gate-v1.json"
    manifest_path.parent.mkdir(parents=True)
    def check(ident, script, dependencies=()):
        return {"id": ident, "required": True, "timeoutSeconds": 5,
                "dependsOn": list(dependencies), "requiredTools": [sys.executable],
                "command": [sys.executable, "-c", script]}
    manifest = {"schemaVersion": 1, "checks": [
        check("target-failure", code),
        check("later-failure", "raise SystemExit(3)"),
        check("would-be-blocked", "raise SystemExit(99)", ["later-failure"]),
    ]}
    manifest_path.write_text(json.dumps(manifest))
    private = tmp_path / ".artifacts/complete-gate/fixture"
    run_gate(manifest, tmp_path, private, source_commit=BINDING["headCommit"])
    summary = gate_project(
        tmp_path, head=BINDING["headCommit"], base=BINDING["baseCommit"],
        tree=BINDING["sourceTree"], run_id=BINDING["githubRunId"], attempt="2",
        gate_outcome="failure", repetitions_outcome="skipped",
    )
    summary_file = tmp_path / "gate-summary.json"
    summary_file.write_text(json.dumps(summary))
    return private, summary_file


def target(report):
    return next(row for row in report["checks"] if row["id"] == "target-failure")


def test_recovers_first_failure_after_passing_retry_without_copying_log(tmp_path):
    command = (
        "from pathlib import Path; import sys; marker = Path('previous-attempt'); "
        "retried = marker.exists(); marker.touch(); "
        f"print('ok' if retried else {('segmentation fault ' + PRIVATE)!r}); "
        "sys.exit(0 if retried else 8)"
    )
    _, summary = fixture(tmp_path, command)
    result = sidecar.project(tmp_path, summary, expected=BINDING)
    assert result["observation"] == "validated-private-receipt"
    assert result["gateSummarySha256"] == hashlib.sha256(summary.read_bytes()).hexdigest()
    assert target(result) == {"id": "target-failure", "status": "passed", "attempts": 2,
                              "observation": "first-attempt-observed",
                              "firstAttemptReason": "nonzero-exit", "firstAttemptExitCode": 8}
    text = json.dumps(result)
    assert PRIVATE not in text and str(tmp_path) not in text
    assert "would-be-blocked" not in text


@pytest.mark.parametrize("mode", ["log", "public-row", "wrong-head", "private-link"])
def test_tamper_does_not_produce_sidecar(tmp_path, mode):
    private, summary = fixture(tmp_path, "raise SystemExit(4)")
    expected = BINDING.copy()
    if mode == "log":
        log = private / "target-failure.log"
        log.write_bytes(log.read_bytes().replace(b"exit 4", b"exit 9"))
    elif mode == "public-row":
        report = json.loads(summary.read_text())
        target(report)["exitCode"] = 9
        summary.write_text(json.dumps(report))
    elif mode == "wrong-head":
        expected["headCommit"] = "d" * 40
    else:
        log = private / "target-failure.log"
        alias = tmp_path / "same-bytes"
        log.rename(alias)
        log.symlink_to(alias)
    with pytest.raises((ValueError, OSError)):
        sidecar.project(tmp_path, summary, expected=expected)


def test_per_log_budget_and_valid_independent_check(tmp_path):
    _, summary = fixture(tmp_path, f"print('x' * {sidecar.LIMIT}); raise SystemExit(4)")
    result = sidecar.project(tmp_path, summary, expected=BINDING)
    assert target(result)["observation"] == "log-over-budget"
    assert next(row for row in result["checks"] if row["id"] == "later-failure")["firstAttemptExitCode"] == 3


def test_validation_budget_fails_closed(tmp_path, monkeypatch):
    _, summary = fixture(tmp_path, "raise SystemExit(4)")
    monkeypatch.setattr(sidecar, "TOTAL_LIMIT", 1)
    result = sidecar.project(tmp_path, summary, expected=BINDING)
    assert result["observation"] == "private-validation-over-budget"
    assert result["checks"] == []


def test_missing_receipt_does_not_guess_status(tmp_path):
    receipt, summary = fixture(tmp_path, "raise SystemExit(4)")
    (receipt / "result.json").unlink()
    result = sidecar.project(tmp_path, summary, expected=BINDING)
    assert result["observation"] == "private-receipt-unavailable"
    assert result["checks"] == []


@pytest.mark.parametrize("raw,observed", [
    (b"=== attempt 1 timeout after 5 seconds ===\n=== attempt 2 exit 0 ===", "timeout"),
    (b"=== attempt 1 exit -11 ===\n=== attempt 2 exit 0 ===", "process-signal"),
    (b"=== attempt 1 timeout after 6 seconds ===\n=== attempt 2 exit 0 ===", None),
    (b"=== attempt 1 exit 8 ===\n=== attempt 2 exit 0 ===\n=== attempt 2 exit 0 ===", None),
    (b"private text before first fence\n=== attempt 1 exit 8 ===\n=== attempt 2 exit 0 ===", None),
    (b"=== attempt 1 exit 8 ===\n=== attempt 2 malicious ===\n=== attempt 2 exit 0 ===", None),
])
def test_attempt_boundaries(raw, observed):
    result = sidecar.first_attempt(raw, attempts=2, exit_code=0, timeout=5)
    assert result.get("firstAttemptReason") == observed
    if observed is None:
        assert result == {"observation": "attempt-boundaries-unverified"}
