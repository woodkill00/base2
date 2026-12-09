import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from required_visual_failure_details import CHECKS, marker_counts, project, verified_read
from scripts.python.run_complete_gate import run_gate


class VisualFailureDetailsTests(unittest.TestCase):
    def test_exact_project_omits_raw_log_and_rejects_wrong_attempt(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            def git(*args):
                return subprocess.check_output(
                    ["git", *args], cwd=root, text=True, stderr=subprocess.PIPE).strip()
            git("init", "-q")
            git("-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                "commit", "--allow-empty", "-qm", "fixture")
            head, tree = git("rev-parse", "HEAD"), git("rev-parse", "HEAD^{tree}")
            out = root / ".artifacts" / "complete-gate" / "fixture"
            manifest = {"schemaVersion": 1, "checks": [
                {"id": key, "command": [sys.executable, "-c",
                    "print('invalid-reference-set confidential-fixture'); raise SystemExit(1)"],
                 "required": True, "timeoutSeconds": 10, "requiredTools": [],
                 "dependsOn": []} for key in CHECKS]}
            result = run_gate(manifest, root, out, source_commit=head)
            safe = root / "public"
            safe.mkdir()
            (safe / "gate-summary.json").write_text(json.dumps(
                {"headCommit": head, "sourceTree": tree, "githubRunId": "123",
                 "githubRunAttempt": 2, "checks": result["checks"]}))
            with patch.dict(os.environ, {"GITHUB_RUN_ID": "123", "GITHUB_RUN_ATTEMPT": "2"}):
                report = project(root, safe)
                self.assertEqual([r["markers"] for r in report["checks"]],
                                 [{"invalid-reference-set": 1}] * len(CHECKS))
                self.assertNotIn("confidential-fixture", json.dumps(report))
                self.assertEqual(report["githubRunAttempt"], 2)
            with patch.dict(os.environ, {"GITHUB_RUN_ID": "123", "GITHUB_RUN_ATTEMPT": "3"}):
                with self.assertRaises(ValueError):
                    project(root, safe)

    def test_fixed_markers_and_bounded_content(self):
        self.assertEqual(marker_counts(b"invalid-reference-set invalid-reference-set arbitrary"),
                         {"invalid-reference-set": 2})
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "log"
            path.write_bytes(b"fixed")
            self.assertEqual(verified_read(path, hashlib.sha256(b"fixed").hexdigest(), 5), b"fixed")
            with self.assertRaises(ValueError):
                verified_read(path, "0" * 64, 5)
            with self.assertRaises(ValueError):
                verified_read(path, None, 4)


if __name__ == "__main__":
    unittest.main()
