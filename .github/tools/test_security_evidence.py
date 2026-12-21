import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / ".github/tools"))
try:
    import security_evidence as evidence
    from run_evidence import MAX_SECURITY_OUTCOMES, MAX_STEPS, finalize
finally:
    sys.path.pop(0)


class SecurityEvidenceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "report.json"

    def test_pip_projection(self):
        dep = dict(name="requests", version="2.32.1", vulns=[
            dict(id="CVE-2026-1234", description="credentials", url="https://user:private")])
        self.path.write_text(json.dumps(dict(dependencies=[
            dep, dict(dep, name="ghp_private"), dict(dep, version="2.1+secret"),
            dict(dep, name="private@example.org"), dict(dep, vulns=[dict(id="private")])])))
        report = evidence.summarize(self.path, "pip-audit", "")
        self.assertTrue(report["missing"])
        self.assertEqual(report["findings"], [dict(package="requests", version="2.32.1",
                         advisory="CVE-2026-1234", severity="unknown")])
        self.assertNotRegex(json.dumps(report), "private|secret|credentials")

    def test_grype_source_binding_and_limit(self):
        row = dict(package="libxml2", installedVersion="1:2.12.1-r1",
                   advisory="CVE-2026-1000", gateSeverity="high")
        self.path.write_text(json.dumps(dict(sourceCommit="a"*40, status="attributed",
                             rows=[dict(row, gateSeverity="low")] + [row]*41)))
        result = evidence.summarize(self.path, "sbom-scan", "a"*40)
        self.assertTrue(result["truncated"])
        self.assertEqual(len(result["findings"]), 40)
        self.assertEqual(result["findings"][0]["severity"], "high")
        self.assertFalse(evidence.summarize(self.path, "sbom-scan", "b"*40)["findings"])

    def test_missing_truncated_symlink(self):
        def read():
            return evidence.summarize(self.path, "pip-audit", "")
        self.assertTrue(read()["missing"])
        self.path.write_text('{"dependencies":')
        self.assertTrue(read()["truncated"])
        self.path.write_text('{"dependencies":[]}')
        with mock.patch.object(evidence, "LIMIT", 4):
            self.assertTrue(read()["truncated"])
        target = self.path.rename(self.path.with_suffix(".other"))
        self.path.symlink_to(target)
        self.assertTrue(read()["missing"])

    def test_outcomes_and_uploads(self):
        workflow = (ROOT / ".github/workflows/security.yml").read_text()
        jobs = workflow.split("      - name: Summarize security step outcomes")
        self.assertEqual(len(jobs), 9)
        for before, after in zip(jobs, jobs[1:]):
            ids = re.findall(r"^        id: ([\w-]+)", before, re.M)
            block = after.split("      - name: Write job evidence receipt")[0]
            self.assertEqual(ids, re.findall(r"steps\.([\w-]+)\.outcome", block))
            self.assertLessEqual(len(ids), MAX_SECURITY_OUTCOMES)
            self.assertEqual(block.count("if: always()"), 2)
            self.assertIn("/security-evidence/summary.json", block)
            self.assertNotIn("continue-on-error", block)
            self.assertNotIn("toJSON", block)
        self.assertEqual(workflow.count("/security-evidence/scanner.json"), 2)

    def test_security_outcome_limit_and_root_step(self):
        workflow = (ROOT / ".github/workflows/security.yml").read_text()
        head = workflow.split("      - name: Summarize security step outcomes")[0]
        ids = re.findall(r"^        id: ([\w-]+)", head, re.M)
        preflight = ids.index("inspector-mediainfo-http-unit")
        definitions = ids.index("inspector-mediainfo-fresh-definitions")
        self.assertEqual(definitions, preflight + 1)
        outcomes = ["success"] * preflight + ["failure"] + ["skipped"] * (len(ids) - preflight - 1)
        finalize(self.path.parent, "security", "failure", outcomes)
        summary = json.loads((self.path.parent / "summary.json").read_text())
        self.assertEqual(len(summary["steps"]), len(ids))
        self.assertEqual(summary["firstFailedStep"], preflight + 1)
        self.assertEqual(summary["steps"][definitions]["outcome"], "skipped")
        self.assertFalse(summary["missing"])
        with self.assertRaises(ValueError):
            finalize(self.path.parent, "security", "success", ["success"] * (MAX_SECURITY_OUTCOMES + 1))
        with self.assertRaises(ValueError):
            finalize(self.path.parent, "backend", "success", ["success"] * (MAX_STEPS + 1))

    def test_first_failure_and_interruptions(self):
        for outcome in ("failure", "cancelled", "timed_out"):
            subprocess.run([sys.executable, "-B", str(ROOT / ".github/tools/run_evidence.py"),
                            "--lane", "security", "--output", str(self.path.parent),
                            "--finalize", "--status", outcome,
                            "--outcomes", "success," + outcome + ",skipped"], check=True)
            summary = json.loads((self.path.parent / "summary.json").read_text())
            self.assertEqual(summary["firstFailedStep"], 2)
            self.assertEqual(summary["jobStatus"], outcome)
