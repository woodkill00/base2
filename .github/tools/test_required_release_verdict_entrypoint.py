"""Exercise the actual required verdict programs against an isolated Git fixture."""

import copy
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import textwrap
import unittest

ROOT = Path(__file__).resolve().parents[2]
WF = ROOT / ".github/workflows/release-process-contract.yml"
NAME = "Base2 required full release verdict"
INVENTORY = Path("scripts/config/complete-gate-v1.json")
VERDICT = "Verify the base-approved exact 134 results"
PRODUCER = "Reject a skipped, failed or cancelled gate job"


def step_program(workflow, name):
    start = f"      - name: {name}\n"
    if workflow.count(start) != 1:
        raise ValueError("expected one production workflow step")
    step = workflow.split(start, 1)[1].split("\n      - name:", 1)[0]
    run = step.split("        run: |\n", 1)[1]
    return textwrap.dedent(run).rstrip() + "\n"


class RequiredReleaseVerdictEntrypoint(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.d = Path(cls.temp.name)
        cls.repo = cls.d / "repo"
        cls.repo.mkdir()
        cls.env = {
            "PATH": os.environ["PATH"], "HOME": cls.temp.name, "LC_ALL": "C",
            "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0",
            "GITHUB_RUN_ID": "12345", "GITHUB_RUN_ATTEMPT": "2", "RUNNER_TEMP": cls.temp.name,
        }
        cls.git("init", "--quiet", "--initial-branch=main")
        cls.git("config", "user.name", "Synthetic fixture")
        cls.git("config", "user.email", "fixture@example.invalid")
        manifest = (ROOT / INVENTORY).read_bytes()
        (cls.repo / INVENTORY).parent.mkdir(parents=True)
        (cls.repo / INVENTORY).write_bytes(manifest)
        cls.git("add", str(INVENTORY))
        cls.git("commit", "--quiet", "-m", "synthetic approved base")
        cls.base = cls.git("rev-parse", "HEAD")
        local_origin = cls.d / "origin"
        cls.git("clone", "--quiet", "--bare", ".", str(local_origin))
        cls.git("remote", "add", "origin", local_origin.as_uri())
        cls.git("checkout", "--quiet", "--detach", cls.base)
        cls.git("commit", "--quiet", "--allow-empty", "-m", "synthetic integration candidate")
        cls.head = cls.git("rev-parse", "HEAD")
        cls.tree = cls.git("rev-parse", "HEAD^{tree}")
        rows = json.loads(manifest)["checks"]
        assert len(rows) == 134 and all(r["required"] is True for r in rows)
        cls.good = dict(
            schemaVersion=1, headCommit=cls.head, baseCommit=cls.base, sourceTree=cls.tree,
            githubRunId=cls.env["GITHUB_RUN_ID"], githubRunAttempt=int(cls.env["GITHUB_RUN_ATTEMPT"]),
            manifestSha256=hashlib.sha256(manifest).hexdigest(), gateStepOutcome="success",
            repetitionsStepOutcome="success", overallStatus="passed", requiredChecks=134,
            checks=[dict(id=r["id"], required=True, status="passed", exitCode=0, attempts=1) for r in rows],
        )
        cls.result = cls.d / "required-release-verdict" / "gate-summary.json"
        cls.result.parent.mkdir()
        cls.workflow = WF.read_text(encoding="utf-8")

    @classmethod
    def git(cls, *args):
        return subprocess.check_output(
            ["git", *args], cwd=cls.repo, env=cls.env, text=True, stderr=subprocess.PIPE,
        ).strip()

    def shell(self, program, **overrides):
        env = dict(self.env, BASE_SHA=self.base, GITHUB_SHA=self.head, **overrides)
        return subprocess.run(
            ["bash", "-e", "-o", "pipefail", "-c", program], cwd=self.repo, env=env,
            capture_output=True, text=True, timeout=10,
        )

    def verify(self, receipt, event="pull_request"):
        self.result.unlink(missing_ok=True)
        if receipt is not None:
            self.result.write_text(json.dumps(receipt), encoding="utf-8")
        return self.shell(step_program(self.workflow, VERDICT), GITHUB_EVENT_NAME=event)

    def test_single_required_identity_has_both_production_events_and_exact_producer(self):
        match = re.compile(r"^    name: " + re.escape(NAME) + r"\s*$", re.M)
        owners = [p.name for p in WF.parent.glob("*.yml") if match.search(p.read_text())]
        self.assertEqual(owners, [WF.name])
        self.assertIn("merge_group:\n    types: [checks_requested]", self.workflow)
        self.assertIn("pull_request:\n    branches: [main]", self.workflow)
        self.assertIn("needs: [required-complete-execution]", self.workflow)
        self.assertIn("needs.required-complete-execution.result", self.workflow)
        self.assertIn("required-complete-gate-${{ github.sha }}-${{ github.run_id }}-${{ github.run_attempt }}", self.workflow)

    def test_producer_status_is_required(self):
        body = step_program(self.workflow, PRODUCER)
        self.assertEqual(self.shell(body, GATE_RESULT="success").returncode, 0)
        for state in ("skipped", "failure", "cancelled", ""):
            with self.subTest(state=state):
                result = self.shell(body, GATE_RESULT=state)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Required release gate did not succeed", result.stdout)

    def test_exact_pr_and_merge_queue_pass_but_push_cannot(self):
        for event in ("pull_request", "merge_group"):
            with self.subTest(event=event):
                r = self.verify(self.good, event)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn("Verified all 134 required checks", r.stdout)
        r = self.verify(self.good, "push")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("ineligible event type", r.stderr)

    def test_green_config_only_cannot_satisfy_native_verdict(self):
        # A real config rehearsal may pass seven stages without running any
        # native check. Its status and exit code are not native gate evidence.
        config = {"status": "passed", "exitCode": 0, "completedStages": 7}
        claimed_counts = {**self.good, **config, "gateStepOutcome": "skipped",
                          "repetitionsStepOutcome": "skipped"}
        prior_source = {**self.good, **config, "headCommit": self.base}
        self.assertEqual(self.git("rev-parse", self.base + "^{tree}"), self.tree)
        for event in ("pull_request", "merge_group"):
            for source, receipt in [("config-only", config), ("counts-with-no-native", claimed_counts),
                                    ("known-prior-head-same-tree", prior_source)]:
                with self.subTest(event=event, source=source):
                    result = self.verify(receipt, event)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("source, run, manifest or execution outcome mismatch", result.stderr)

    def test_missing_wrong_head_wrong_attempt_and_skipped_native_rejected(self):
        cases = [(None, "missing or invalid gate artifact"),
                 ({**self.good, "headCommit": self.base}, "source, run, manifest or execution outcome mismatch"),
                 ({**self.good, "githubRunAttempt": 1}, "unsupported or stale receipt")]
        for mode in ("skipped", "failed", "duplicate", "omitted"):
            receipt = copy.deepcopy(self.good)
            suite = next(r for r in receipt["checks"] if r["id"] == "media-library-visual-release")
            if mode == "skipped":
                suite["status"] = "skipped"
            elif mode == "failed":
                suite.update(status="failed", exitCode=1)
            elif mode == "duplicate":
                receipt["checks"][-1] = receipt["checks"][0]
            else:
                receipt["checks"].remove(suite)
            cases.append((receipt, "missing or surplus gate results" if mode == "omitted" else
                          "gate contains a non-passing, duplicate or invalid result"))
        for event in ("pull_request", "merge_group"):
            for receipt, reason in cases:
                with self.subTest(event=event, reason=reason):
                    result = self.verify(receipt, event)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(reason, result.stderr)


if __name__ == "__main__":
    unittest.main()
