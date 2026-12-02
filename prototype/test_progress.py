import importlib.util
import io
import json
import sys
from pathlib import Path
import tempfile
import unittest

from project_progress import project, reconcile, stream


class ProgressTests(unittest.TestCase):
    def test_stream_rejects_private_or_unbounded_data(self):
        inventory = {"check-a": {"timeoutSeconds": 1, "dependsOn": [], "requiredTools": []}}
        raw = io.BytesIO(
            b'secret\n' + b'X' * 5000 + b'\n'
            b'BASE2_GATE_EVENT {"id":"check-a","state":"attempt_exited","elapsedSeconds":0,"attempt":1,"exitCode":1,"hints":["private"]}\n'
            b'BASE2_GATE_EVENT {"id":"check-a","state":"attempt_exited","elapsedSeconds":0,"attempt":1,"exitCode":1,"hints":["file_missing"],"url":"private"}\n'
            b'BASE2_GATE_EVENT {"id":"check-a","state":"attempt_exited","elapsedSeconds":0,"attempt":1,"exitCode":1,"hints":["file_missing"]}\n')
        events = list(stream(raw, inventory, {"file_missing"}))
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["gateProgress"]["hints"], ["file_missing"])

    def test_real_runner_preserves_failures_and_independent_work(self):
        spec = importlib.util.spec_from_file_location("runner", Path(__file__).resolve().parents[1] /
                                                       "scripts/python/run_complete_gate.py")
        runner = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(runner)

        def check(name, *cmd, depends=(), tools=()):
            return {"id": name, "required": True, "command": list(cmd), "timeoutSeconds": 1,
                    "dependsOn": list(depends), "requiredTools": list(tools)}

        checks = [
            check("launch-error", "/nonexistent-base2-fixture-executable"),
            check("dependent-step", sys.executable, "-c", "raise SystemExit(0)", depends=("launch-error",)),
            check("timeout-step", sys.executable, "-c", "import time;print('missing file', flush=True);time.sleep(10)"),
            check("unavailable-step", sys.executable, "-c", "raise SystemExit(0)", tools=("nonexistent-tool-xyz",)),
            check("invalid-utf8", sys.executable, "-c", "import os;os.write(2,b'No such file or directory: \\xff');raise SystemExit(4)"),
            check("independent-step", sys.executable, "-c", "raise SystemExit(0)"),
        ]
        inv = {check["id"]: check for check in checks}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "receipt"
            events = []
            result = runner.run_gate({"schemaVersion": 1, "checks": checks}, root, target,
                                     source_commit="a"*40, emit_progress=events.append)
            outcome = {row["id"]: row["status"] for row in result["checks"]}
            self.assertEqual(outcome, {"launch-error": "failed", "dependent-step": "not_run",
                                       "timeout-step": "failed", "unavailable-step": "unavailable",
                                       "invalid-utf8": "failed", "independent-step": "passed"})
            persisted = json.loads((target / "progress.json").read_text())["events"]
            self.assertEqual(events, persisted)
            self.assertTrue(all(project(item, inv, runner.DIAGNOSTIC_HINTS) is not None
                                for item in events))
            self.assertTrue(reconcile(events, inv))
            self.assertFalse(reconcile(events[:-1], inv))
            self.assertFalse(reconcile([item for item in events if item["id"] != "timeout-step"], inv))
            self.assertTrue(any(row["state"] == "attempt_launch_failed" for row in events))
            self.assertTrue(any(row["state"] == "attempt_timed_out" for row in events))
            self.assertTrue(any(row.get("hints") == ["file_missing"] for row in events))


if __name__ == "__main__":
    unittest.main()
