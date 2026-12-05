"""Deterministic evidence-path fixtures; do not require a Docker daemon."""
import json
import os
from pathlib import Path
import shutil
import subprocess

import tempfile
import unittest

from scripts.python.ci_evidence import compose_history

ROOT = Path(__file__).resolve().parents[2]
PRIVATE = "unrecognized synthetic stderr must not be published"
DOCKER = r'''#!/bin/sh
for word in "$@"; do
    case "$word" in
      down|up|ps|logs) action="$word"; break ;;
    esac
done
printf '%s\n' "$action" >>"$STUB_LOG"
case "$action" in
    up)
      if [ "$STUB_MODE" = quota ]; then
         printf '%s\n' '429 Too Many Requests' "$PRIVATE_STUB_MARKER" >&2
         exit 42
      fi ;;
    down)
      current="$(grep -c '^down$' "$STUB_LOG")"
      if [ "$current" = 1 ] && [ "$STUB_MODE" = preflight ]; then exit 37; fi
      if [ "$current" = 2 ] && [ "$STUB_MODE" = cleanup ]; then exit 23; fi ;;
esac
exit 0
'''


CASES = [
    ("quota", 42, ["initial-cleanup", "start", "final-cleanup"], [0, 42, 0], False),
    ("preflight", 37, ["initial-cleanup", "final-cleanup"], [37, 0], False),
    ("normal", 0, ["initial-cleanup", "start", "final-cleanup"], [0, 0, 0], True),
    ("cleanup", 1, ["initial-cleanup", "start", "final-cleanup"], [0, 0, 23], True),
    ("inert", 0, [], [], True),
    ("receipt-blocked", 0, [], [], True),
]


def exercise_isolated_entrypoint(tmp_path, mode, code, operations, outs, ran_tests, runner_shell):
    # Isolate the real entrypoint and its secure lock/artifacts from the checkout.
    copy = tmp_path / "checkout"
    for rel in ("scripts/bash/e2e-isolated.sh", "scripts/bash/e2e-isolated-body.sh",
                "scripts/powershell/e2e-isolated.ps1", "scripts/powershell/e2e-isolated-body.ps1",
                "scripts/python/secure_file_lock.py", "scripts/python/observe_isolated_compose.py",
                "scripts/python/compose_start_evidence.py", "scripts/python/release_process_evidence.py"):
        target = copy / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / rel, target)
    (copy / "e2e").mkdir()
    subprocess.run(["git", "init", "-q"], cwd=copy, check=True)
    subprocess.run(["git", "-c", "user.email=test@example.com", "-c", "user.name=CI",
                    "commit", "--allow-empty", "-qm", "synthetic receipt"], cwd=copy, check=True)
    head, tree = (subprocess.check_output(["git", "rev-parse", rev], cwd=copy, text=True).strip()
                  for rev in ("HEAD", "HEAD^{tree}"))
    binds = tmp_path / "bin"
    binds.mkdir()
    for name, body in {"docker": DOCKER,
                       "npm": '#!/bin/sh\nprintf "npm\\n" >>"$STUB_LOG"\n',
                       "curl": '#!/bin/sh\nprintf "200"\n'}.items():
        target = binds / name
        target.write_text(body)
        target.chmod(0o700)
    logs = tmp_path / "docker-operations.txt"
    run_dir = tmp_path / "runner"
    run_dir.mkdir()
    path = run_dir / "base2-compose-stages.jsonl"
    if mode == "receipt-blocked":
        unrelated = tmp_path / "untouched.txt"
        unrelated.write_text("do not touch")
        path.symlink_to(unrelated)
    command = (["bash", "scripts/bash/e2e-isolated.sh"] if runner_shell == "bash" else
               ["pwsh", "-NoProfile", "-File", "scripts/powershell/e2e-isolated.ps1"])
    result = subprocess.run(command, cwd=copy, timeout=30, text=True, capture_output=True, env={
        **os.environ, "PATH": str(binds) + os.pathsep + os.environ["PATH"],
        "STUB_LOG": str(logs), "STUB_MODE": mode, "PRIVATE_STUB_MARKER": PRIVATE,
        "RUNNER_TEMP": str(run_dir), "GITHUB_ACTIONS": "true", "GITHUB_RUN_ID": "123",
        "GITHUB_RUN_ATTEMPT": "2", "BASE2_ISOLATED_COMPOSE_EVIDENCE": "0" if mode == "inert" else "1",
    })
    assert result.returncode == (1 if runner_shell == "pwsh" and code else code), result.stderr
    assert ("npm" in logs.read_text().splitlines()) is ran_tests
    if mode == "receipt-blocked":
        assert unrelated.read_text() == "do not touch"
        assert compose_history(path, head, 123, 2)["status"] == "invalid-evidence"
        assert "evidence unavailable" in result.stderr
        return
    if mode == "inert":
        assert not path.exists()
        return
    assert path.stat().st_mode & 0o777 == 0o600
    raw = path.read_text()
    assert PRIVATE not in raw + result.stdout + result.stderr
    rows = [json.loads(row) for row in raw.splitlines()]
    assert [x["operation"] for x in rows] == operations
    assert [x["exitCode"] for x in rows] == outs
    assert all((x["source"], x["tree"], x["run"], x["attempt"]) == (head, tree, 123, 2) for x in rows)
    assert compose_history(path, head, 123, 2)["status"] == "recorded"
    if mode == "quota":
        assert rows[1]["category"] == "registry-quota"
    if mode == "preflight":
        assert compose_history(path, head, 123, 2)["startEvidence"] == "blocked-by-initial-cleanup"

class IsolatedComposeEvidenceTests(unittest.TestCase):
    def exercise(self, shell):
        for case in CASES:
            with self.subTest(mode=case[0]), tempfile.TemporaryDirectory() as folder:
                exercise_isolated_entrypoint(Path(folder), *case, shell)

    def test_bash_real_entrypoint_with_fake_compose(self):
        self.exercise("bash")

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell is unavailable")
    def test_powershell_real_entrypoint_with_fake_compose(self):
        self.exercise("pwsh")
