"""Exercise the actual workflow reporting shell with early-stop receipts."""

import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path


WORKFLOW = Path(".github/workflows/release-process-contract.yml").read_text()
JOB = WORKFLOW.split("\n  required-complete-execution:\n", 1)[1].split("\n  required-release-verdict:\n", 1)[0]
PRE_SUMMARY, REST = JOB.split("      - name: Summarize setup and execution without environment disclosure\n")
STEP = REST.split("      - name: Project validated private receipts", 1)[0]
MAPPINGS = dict(re.findall(r"^          ([A-Z_]+): \$\{\{ steps\.([a-z-]+)\.outcome \}\}$", STEP, re.M))
RUN = "\n".join(line[10:] for line in STEP.split("        run: |\n", 1)[1].splitlines())


class RequiredGateStageSummary(unittest.TestCase):
    def render(self, failed=None, value="failure", omitted=None, skipped=None):
        env = {key: "success" for key in MAPPINGS}
        if failed:
            for key in list(env)[list(env).index(failed):]:
                env[key] = "skipped"
            env[failed] = value
        env.pop(omitted, None)
        if skipped:
            env[skipped] = "skipped"
        with tempfile.TemporaryDirectory() as tmp:
            evidence = Path(tmp) / "complete-gate-evidence"
            evidence.mkdir(mode=0o700)  # The runner preflight may already create it.
            summary = Path(tmp) / "github-summary"
            subprocess.run(
                ["bash", "-e", "-c", RUN],
                env={**env, "PATH": os.defpath, "RUNNER_TEMP": tmp, "GITHUB_STEP_SUMMARY": str(summary)},
                check=True,
            )
            stages = (evidence / "stages.md").read_text()
            self.assertEqual(summary.read_text(), stages)
            return stages

    def test_reports_actual_order(self):
        order = re.findall(r"^\| ([A-Z_]+) \|", self.render(), re.M)
        workflow_order = re.findall(r"^        id: ([a-z-]+)$", PRE_SUMMARY, re.M)
        self.assertEqual([MAPPINGS[key] for key in order], workflow_order)

    def test_early_stop_names_actual_cause(self):
        for failed in ("CHECKOUT", "VISUAL_RUNNER_PREFLIGHT", "VISUAL_POLICY", "MEDIA_CATALOG", "ANCESTRY"):
            with self.subTest(failed=failed):
                stages = self.render(failed)
                self.assertIn(f"First non-successful stage: {failed} (failure).", stages)
                self.assertIn("Visual browser details: not run (complete gate skipped).", stages)

    def test_empty_and_unknown_outcomes_are_bounded(self):
        self.assertIn("CHECKOUT (not-run)", self.render("CHECKOUT", omitted="CHECKOUT"))
        stages = self.render("VISUAL_POLICY", "| unwanted content |")
        self.assertIn("VISUAL_POLICY (unknown)", stages)
        self.assertNotIn("unwanted content", stages)

    def test_attempted_gate_is_not_reported_as_skipped(self):
        self.assertIn("GATE (failure)", self.render("GATE"))
        self.assertNotIn("details: not run", self.render("GATE"))
        self.assertNotIn("First non-successful stage", self.render())

    def test_optional_skip_does_not_mask_later_failure(self):
        stages = self.render("GATE", skipped="MEDIA_PROTECTED")
        self.assertIn("First non-successful stage: GATE (failure).", stages)
        self.assertNotIn("First non-successful stage", self.render(skipped="MEDIA_PROTECTED"))

    def test_only_explicitly_skipped_gate_avoids_strict_projection(self):
        detail = JOB.split("        id: visual-failure-details\n", 1)[1].split("\n\n", 1)[0]
        self.assertIn("steps.package.outcome == 'success' && steps.gate.outcome != 'skipped'", detail)
        self.assertIn("python3 .github/tools/required_visual_failure_details.py", detail)
