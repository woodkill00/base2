import os
from pathlib import Path
import subprocess
import tempfile
import textwrap
import unittest


class RequiredGateStageSummary(unittest.TestCase):
    def run_summary(self, outcomes, *, block_output=False):
        workflow = Path(__file__).resolve().parents[1] / "workflows/release-process-contract.yml"
        text = workflow.read_text(encoding="utf-8")
        self.assertIn("id: exact_checkout", text)
        step = text.split("- name: Summarize setup and execution without environment disclosure", 1)[1]
        step = step.split("      - name:", 1)[0]
        self.assertIn("steps.exact_checkout.outcome", step)
        shell = textwrap.dedent(step.split("run: |\n", 1)[1])
        with tempfile.TemporaryDirectory() as tmp:
            temp = Path(tmp)
            summary = temp / "summary.md"
            if block_output:
                (temp / "complete-gate-evidence").touch()
            result = subprocess.run(
                ["bash", "-c", shell],
                env={"PATH": os.defpath, "RUNNER_TEMP": tmp, "GITHUB_STEP_SUMMARY": str(summary), **outcomes},
                capture_output=True, text=True, timeout=5,
            )
            return result, summary.read_text() if summary.exists() else ""

    def test_checkout_failure_beats_later_skipped_steps(self):
        result, summary = self.run_summary({"CHECKOUT": "failure", "SOURCE": "skipped", "GATE": "skipped"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("first_non_success_stage=CHECKOUT outcome=failure gate=skipped", result.stdout)
        self.assertIn("| SOURCE | skipped |", summary)

    def test_missing_or_unknown_status_is_not_echoed(self):
        result, summary = self.run_summary({"CHECKOUT": "success", "SOURCE": "sample-untrusted-text"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("first_non_success_stage=SOURCE outcome=missing", result.stdout)
        self.assertNotIn("sample-untrusted-text", result.stdout + summary)

    def test_retains_first_failure_even_when_summary_cannot_be_written(self):
        result, summary = self.run_summary({"CHECKOUT": "cancelled"}, block_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("first_non_success_stage=CHECKOUT outcome=cancelled", result.stdout)
        self.assertEqual(summary, "")

    def test_gate_failure_and_all_success_are_distinct(self):
        names = "CHECKOUT SOURCE ANCESTRY PYTHON NODE DEPENDENCIES BROWSERS FONTS IMAGES CLEAN REPETITIONS GATE"
        success = dict.fromkeys(names.split(), "success")
        result, _ = self.run_summary(success)
        self.assertIn("first_non_success_stage=none outcome=none gate=success", result.stdout)
        result, _ = self.run_summary({**success, "GATE": "failure"})
        self.assertIn("first_non_success_stage=GATE outcome=failure gate=failure", result.stdout)
