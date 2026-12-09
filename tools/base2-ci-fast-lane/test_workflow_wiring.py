"""Branch-local wiring checks; never calls GitHub or runs a browser."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[2]
NAME = ".github/workflows/frontend-build-reuse-shadow.yml"


class ManualWiringTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = yaml.load((ROOT / NAME).read_text(), Loader=yaml.BaseLoader)
        cls.fast = cls.data["jobs"]["manual-fast-lane"]

    def test_only_manual_job_can_execute_on_dispatch(self):
        self.assertEqual({"contents": "read"}, self.data["permissions"])
        self.assertEqual({"workflow_dispatch", "pull_request"}, set(self.data["on"]))
        self.assertIn("github.event_name == 'workflow_dispatch'", self.fast["if"])
        for name in ("build", "consume", "shadow-verdict"):
            self.assertIn("github.event_name == 'pull_request'", self.data["jobs"][name]["if"])
        self.assertEqual({"base_sha", "head_sha"}, set(self.data["on"]["workflow_dispatch"]["inputs"]))
        for field in self.data["on"]["workflow_dispatch"]["inputs"].values():
            self.assertEqual("true", field["required"])
            self.assertEqual("string", field["type"])

    def test_cheap_checks_gate_both_browser_setup_and_one_build(self):
        steps = self.fast["steps"]
        indexes = {step.get("id"): i for i, step in enumerate(steps) if "id" in step}
        pre, browser = (indexes[key] for key in ("cheap-preflight", "verified-browser"))
        self.assertLess(pre, browser)
        for i, step in enumerate(steps):
            body = step.get("run", "")
            if "npm " in body or "setup-node" in step.get("uses", "") or i == browser:
                self.assertGreater(i, pre)
                self.assertNotIn("always()", step.get("if", ""))
            if body:
                subprocess.run([shutil.which("bash"), "-n"], input=body, text=True, check=True)
        self.assertEqual(1, sum("preflight.py " in step.get("run", "") for step in steps))
        self.assertEqual(1, sum("qualify.sh --shared-only" in step.get("run", "") for step in steps))

    def test_existing_evidence_registration_and_observed_success_gate(self):
        receipt = json.loads((ROOT / "scripts/config/ci-evidence.json").read_bytes())[NAME]
        self.assertFalse(receipt["expectPr"])
        known = {s["name"]: s for s in self.fast["steps"] if s["name"] in receipt["steps"]}
        self.assertEqual({"Build the exact frontend once and retain bounded outcomes",
                          "Report exact run outcome without treating a skip as a pass",
                          "Retain job evidence receipt"}, set(known))
        summary = known["Report exact run outcome without treating a skip as a pass"]["run"]
        for first, second, status in (("success", "success", 0), ("skipped", "success", 1),
                                      ("success", "skipped", 1), ("failure", "success", 1)):
            with tempfile.TemporaryDirectory() as d:
                proc = subprocess.run([shutil.which("bash"), "-e", "-c", summary],
                                      env={**os.environ, "PREFLIGHT_RESULT": first, "BROWSER_RESULT": second,
                                           "GITHUB_STEP_SUMMARY": str(Path(d) / "summary")},
                                      check=False, timeout=5)
                self.assertEqual(status, proc.returncode)

    def test_dispatch_rejects_wrong_head_stale_base_and_unmerged_before_preflight(self):
        script = self.fast["steps"][1]["run"]
        head, base = "a"*40, "b"*40
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)
            git = path / "git"
            git.write_text("""#!/bin/sh
case "$1 $2" in
  'rev-parse HEAD') printf '%s\\n' "$ACTUAL_HEAD" ;;
  'rev-parse refs/remotes/origin/main') printf '%s\\n' "$ACTUAL_BASE" ;;
  'merge-base --is-ancestor') exit "$UNMERGED" ;;
  'status --porcelain') printf '%s' "$DIRTY" ;;
  *) exit 1 ;;
esac
""")
            python = path / "python3"
            python.write_text("#!/bin/sh\nprintf 'ran' > \"$MARKER\"\n")
            for p in (git, python):
                p.chmod(0o700)
            env = {**os.environ, "PATH": d, "GITHUB_SHA": head, "EXPECTED_HEAD": head,
                   "EXPECTED_BASE": base, "ACTUAL_HEAD": head, "ACTUAL_BASE": base,
                   "MARKER": str(path / "marker"), "UNMERGED": "0", "DIRTY": ""}
            for update in ({}, {"EXPECTED_HEAD": "0"*40}, {"ACTUAL_HEAD": "0"*40},
                           {"ACTUAL_BASE": "0"*40}, {"UNMERGED": "1"}, {"DIRTY": "M path"}):
                marker = Path(env["MARKER"])
                if marker.exists():
                    marker.unlink()
                result = subprocess.run([shutil.which("bash"), "-c", script],
                                        env=env | update, timeout=5, check=False)
                self.assertEqual(not update, result.returncode == 0)
                self.assertEqual(not update, marker.exists())
