import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from scripts.python import renew_media_visual_review as renewal


class MediaRenewalTests(unittest.TestCase):
    source = "a" * 40
    tree = "b" * 40
    report = {"stats": {"expected": 24, "skipped": 12, "unexpected": 0, "flaky": 0}}

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.snap = self.root / renewal.SNAPSHOTS
        self.snap.mkdir(parents=True)
        self.review_path = self.root / renewal.REVIEW
        self.review_path.parent.mkdir(parents=True)
        self.members = [f"still-{i:02}.png" for i in range(24)]
        self.previous = {"sourceCommit": "c"*40, "screenshots": self.members}
        self.review_path.write_text(json.dumps(self.previous))
        for name in [*self.members, *(f"sequence-{i}.png" for i in range(141))]:
            (self.snap / name).touch()
        patcher = patch.object(renewal, "ROOT", self.root)
        patcher.start()
        self.addCleanup(patcher.stop)

    def receipt(self):
        return json.loads(next(self.root.glob(".artifacts/*/*/receipt.json")).read_text())

    def test_unchanged_only_does_not_accept_sequence_changes(self):
        with patch.object(renewal, "git", side_effect=[self.previous["sourceCommit"], "sequence-003.png"]):
            with self.assertRaisesRegex(ValueError, "separate_review"):
                renewal.verify_references(self.previous, self.source)

    def test_reports_reject_wrong_count_flaky_and_malformed(self):
        for change in ("expected", "skipped", "unexpected", "flaky"):
            with self.subTest(change=change), self.assertRaises(ValueError):
                renewal.validate_results({"stats": {**self.report["stats"], change: -1}})
        for report in (None, {"stats": []}, {**self.report, "errors": ["error"]},
                       {"stats": {**self.report["stats"], "flaky": False}}):
            with self.assertRaises(ValueError):
                renewal.validate_results(report)

    def execute(self, outcome, *, identity=None):
        with patch.dict(os.environ, {"PW_TEST_CONNECT_WS_ENDPOINT": "ws://forbidden",
                                     "PLAYWRIGHT_JSON_OUTPUT_FILE": "/forbidden"}), patch.object(
            renewal, "source_identity", side_effect=identity or [(self.source, self.tree)]*2
        ), patch.object(renewal, "verify_references"), patch.object(renewal.subprocess, "run") as run:
            if isinstance(outcome, BaseException):
                run.side_effect = outcome
            else:
                run.return_value = outcome
            renewal.renew()
            return run.call_args

    def test_native_readonly_invocation_bound_to_source_tree(self):
        args = self.execute(SimpleNamespace(returncode=0, stdout=json.dumps(self.report), stderr=""))
        self.assertEqual(args.args[0][:4], ["npm", "run", "test:media-release", "--"])
        self.assertIn("--update-snapshots=none", args.args[0])
        self.assertNotIn("PW_TEST_CONNECT_WS_ENDPOINT", args.kwargs["env"])
        self.assertNotIn("PLAYWRIGHT_JSON_OUTPUT_FILE", args.kwargs["env"])
        self.assertEqual(self.receipt()["sourceTree"], self.tree)
        self.assertEqual(self.receipt()["status"], "passed")
        self.assertEqual(json.loads(self.review_path.read_text())["sourceCommit"], self.source)

    def test_timeout_retains_partial_native_error(self):
        with self.assertRaisesRegex(ValueError, "comparison_timeout"):
            self.execute(subprocess.TimeoutExpired(["npm"], 300, output=b"partial", stderr=b"first failure"))
        self.assertEqual(self.receipt()["stage"], "native-comparison")
        self.assertEqual(next(self.root.glob(".artifacts/*/*/runner.stderr.log")).read_text(), "first failure")
        self.assertEqual(json.loads(self.review_path.read_text()), self.previous)

    def test_nonzero_and_launch_errors_do_not_write_review(self):
        for outcome in (OSError("spawn rejected"), SimpleNamespace(returncode=2, stdout=json.dumps(self.report), stderr="real failure")):
            with self.subTest(outcome=outcome), self.assertRaisesRegex(ValueError, "comparison_"):
                self.execute(outcome)
            self.assertEqual(json.loads(self.review_path.read_text()), self.previous)

    def test_source_tree_change_rejected_after_green_native(self):
        with self.assertRaisesRegex(ValueError, "source_changed"):
            self.execute(SimpleNamespace(returncode=0, stdout=json.dumps(self.report), stderr=""),
                         identity=[(self.source, self.tree), (self.source, "d"*40)])
        self.assertEqual(self.receipt()["stage"], "source-postflight")
        self.assertEqual(json.loads(self.review_path.read_text()), self.previous)
