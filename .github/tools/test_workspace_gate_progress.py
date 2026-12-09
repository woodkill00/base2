import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

from scripts.python.run_complete_gate import run_gate
from workspace_gate_progress import CASES, CHECK, LIMIT, PROJECTS, project, summarize

TITLE = "workspace records and schema are accessible, responsive, and visually stable"
MARKER = f"[57/60] [webkit-mobile] › e2e/workspace/workspace-release.spec.ts:774:5 › {TITLE}"
FENCE = "=== attempt 1 timeout after 300 seconds ===\n"


class WorkspaceProgressTest(unittest.TestCase):
    def parse(self, text, attempts=1, code=None):
        return summarize(text.encode(), attempts=attempts, exit_code=code, timeout_seconds=300)

    def test_real_subprocess_timeout_projects_bound_private_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            head, base, tree = "a" * 40, "b" * 40, "c" * 40
            command = (f"import time; print({MARKER!r}, flush=True); "
                       "print('synthetic_secret=DO_NOT_PUBLISH', flush=True); time.sleep(8)")
            manifest = {"schemaVersion": 1, "checks": [{
                "id": CHECK, "command": [sys.executable, "-c", command],
                "required": True, "timeoutSeconds": 1, "dependsOn": [], "requiredTools": [],
            }]}
            p = root / "scripts/config/complete-gate-v1.json"
            p.parent.mkdir(parents=True)
            manifest_bytes = json.dumps(manifest).encode()
            p.write_bytes(manifest_bytes)
            evidence = root / ".artifacts/complete-gate/fixture"
            receipt = run_gate(manifest, root, evidence, source_commit=head)
            self.assertEqual(receipt["overallStatus"], "failed")
            row, = receipt["checks"]
            summary = root / "gate-summary.json"
            summary.write_text(json.dumps({
                "headCommit": head, "baseCommit": base, "sourceTree": tree, "githubRunId": "7",
                "githubRunAttempt": 2, "manifestSha256": hashlib.sha256(manifest_bytes).hexdigest(),
                "checks": [{key: row[key] for key in (
                    "id", "status", "exitCode", "attempts", "startedAt", "finishedAt",
                )} | {"reason": "timeout"}],
            }))
            report = project(root, summary)
            self.assertEqual(report["gateSummarySha256"], hashlib.sha256(summary.read_bytes()).hexdigest())
            self.assertEqual(report["gateStatus"], "failed")
            self.assertEqual(report["githubRunAttempt"], 2)
            self.assertEqual(report["timeoutSeconds"], 1)
            first, = report["attempts"]
            self.assertEqual(first, {"attempt": 1, "outcome": "timeout", "exitCode": None,
                "observedStarts": 1, "lastObservedStart": {
                    "ordinal": 57, "project": "webkit-mobile", "case": "records-schema"}})
            self.assertNotIn("DO_NOT_PUBLISH", json.dumps(report))
            (evidence / (CHECK + ".log")).write_bytes(b"substituted")
            with self.assertRaises(ValueError):
                project(root, summary)

    def test_first_failure_preserved_when_retry_passes(self):
        result = self.parse(FENCE + "\x1b[1A\x1b[2K" + MARKER + "\n" +
                            "=== attempt 2 exit 0 ===\n" + MARKER.replace("57/60", "2/60"), 2, 0)
        self.assertEqual([r["outcome"] for r in result["attempts"]], ["timeout", "exit"])
        self.assertEqual([r["lastObservedStart"]["ordinal"] for r in result["attempts"]], [57, 2])

    def test_untrusted_and_truncated_lines_do_not_publish(self):
        for marker in [MARKER + " secret", MARKER.replace("webkit-mobile", "external-project"),
                       MARKER.replace("workspace-release.spec.ts", "other.spec.ts"),
                       MARKER.replace("57/60", "61/60"), MARKER.replace("57/60", "57/59"),
                       "prefix " + MARKER, MARKER[:-2]]:
            with self.subTest(marker=marker):
                self.assertEqual(self.parse(FENCE + marker)["observation"], "no-start-markers")

    def test_attempt_binding_and_ambiguous_inputs(self):
        self.assertEqual(self.parse(FENCE + MARKER, code=1)["observation"], "attempt-boundaries-unverified")
        self.assertEqual(self.parse(FENCE + MARKER + "\n" + MARKER.replace("57/60", "56/60"))["observation"],
                         "ambiguous-start-markers")
        self.assertEqual(self.parse(FENCE + MARKER + "\n" + MARKER)["attempts"][0]["observedStarts"], 1)
        self.assertEqual(self.parse(FENCE + "x" * LIMIT)["observation"], "log-over-budget")

    def test_test_inventory_uses_current_config_and_exact_titles(self):
        cfg = Path("react-app/playwright.workspace-release.config.mjs").read_text()
        spec = Path("react-app/e2e/workspace/workspace-release.spec.ts").read_text()
        for browser in PROJECTS:
            self.assertIn(f"'{browser}'", cfg)
        for title in CASES:
            self.assertIn(f"'{title}'", spec)


if __name__ == "__main__":
    unittest.main()
