from pathlib import Path
import os
import unittest
from unittest.mock import patch

import preflight as probe


class PreflightTests(unittest.TestCase):
    def test_wrong_source_and_dirty_checkout_stop_before_tests(self):
        head, base, tree = ("a" * 40, "b" * 40, "c" * 40)
        for result in ([tree, "d" * 40], [tree, head, "M django/example.py"]):
            with patch.object(probe, "git", side_effect=result):
                with self.assertRaisesRegex(ValueError, "source-dirty-or-head-mismatch"):
                    probe.source(head, base)

    def test_mismatch_base_fails_closed(self):
        head, base, tree = ("a" * 40, "b" * 40, "c" * 40)
        with patch.object(probe, "git", side_effect=[tree, head, "", "c" * 40]):
            with self.assertRaisesRegex(ValueError, "base-not-in-candidate-history"):
                probe.source(head, base)

    def test_django_uses_same_fixture_set_and_coverage_floor(self):
        args = probe.django_argv(Path("/tmp/virtual/python"), Path("/tmp/probe"))
        self.assertIn("not integration", args)
        self.assertIn("--cov-fail-under=60", args)
        self.assertIn("--junitxml=/tmp/probe/django.xml", args)
        self.assertNotIn("--no-migrations", args)

    def test_exec_removes_provider_and_does_not_hide_first_failure(self):
        binding = {"source": "a" * 40, "tree": "b" * 40, "attempt": 1, "run": 7}
        with patch.object(probe, "source", return_value=binding), patch.object(probe, "contract", return_value=30):
            self.addCleanup(os.environ.pop, "PROVIDER_SECRET_FOR_TEST", None)
            os.environ["PROVIDER_SECRET_FOR_TEST"] = "not passed"
            def run(*_args):
                self.assertNotIn("PROVIDER_SECRET_FOR_TEST", os.environ)
                return {"state": "failed"}
            with patch.object(probe, "run_stage", side_effect=run):
                rows = probe.execute([probe.STEPS[0]], binding, "c" * 40, Path("/tmp"), Path("/tmp/python"))
            self.assertEqual([{"state": "failed"}], rows)
            self.assertEqual("not passed", os.environ["PROVIDER_SECRET_FOR_TEST"])
