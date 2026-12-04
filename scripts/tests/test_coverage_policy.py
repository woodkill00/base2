import copy
from datetime import date
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest


MODULE_PATH = Path(__file__).parents[1] / "python" / "coverage_policy.py"
RUNNER_PATH = Path(__file__).parents[1] / "python" / "run_coverage_policy.py"


def load_module():
    spec = importlib.util.spec_from_file_location("coverage_policy", MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def policy():
    return {
        "schemaVersion": 1,
        "changedLines": {"minimumPercent": 90},
        "surfaces": [{
            "id": "api-runtime", "label": "API runtime", "scope": "api excluding tests",
            "baselineStatus": "measured", "baseline": {"lines": 50}, "floors": {"lines": 49},
        }],
        "exceptions": [],
    }


class CoveragePolicyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.coverage = load_module()
        spec = importlib.util.spec_from_file_location("run_coverage_policy", RUNNER_PATH)
        cls.runner = importlib.util.module_from_spec(spec)
        sys_path = __import__("sys").path
        sys_path.insert(0, str(RUNNER_PATH.parent))
        try:
            spec.loader.exec_module(cls.runner)
        finally:
            sys_path.pop(0)

    def test_accepts_measured_floor_at_or_below_baseline(self):
        self.assertEqual([], self.coverage.validate_policy(policy()))

    def test_rejects_duplicate_unmeasured_and_inflated_surfaces(self):
        candidate = policy()
        duplicate = copy.deepcopy(candidate["surfaces"][0])
        duplicate["baselineStatus"] = "unmeasured"
        duplicate["floors"]["lines"] = 51
        candidate["surfaces"].append(duplicate)
        findings = self.coverage.validate_policy(candidate)
        self.assertTrue(any("unique" in finding for finding in findings))
        self.assertTrue(any("not measured" in finding for finding in findings))
        self.assertTrue(any("exceeds" in finding for finding in findings))

    def test_rejects_expired_or_ownerless_exception(self):
        candidate = policy()
        candidate["exceptions"] = [{"id": "COV-001", "surface": "api-runtime", "expiresOn": "2025-01-01"}]
        findings = self.coverage.validate_policy(candidate, today=date(2026, 8, 24))
        self.assertTrue(any("lacks owner" in finding for finding in findings))
        self.assertTrue(any("expired" in finding for finding in findings))

    def test_summarizes_python_runtime_and_excludes_tests(self):
        report = {"files": {
            "api/main.py": {"summary": {"covered_lines": 8, "num_statements": 10, "covered_branches": 3, "num_branches": 4}},
            "api/tests/test_main.py": {"summary": {"covered_lines": 100, "num_statements": 100, "covered_branches": 10, "num_branches": 10}},
        }}
        summary = self.coverage.summarize_python_coverage(report, ["/tests/"])
        self.assertEqual({"lines": 80.0, "statements": 80.0, "branches": 75.0}, summary)

    def test_summarizes_lcov_without_averaging_file_percentages(self):
        report = "LF:10\nLH:8\nBRF:4\nBRH:3\nFNF:2\nFNH:1\nend_of_record\nLF:10\nLH:10\nBRF:6\nBRH:6\nFNF:2\nFNH:2\n"
        self.assertEqual({"lines": 90.0, "branches": 90.0, "functions": 75.0}, self.runner.summarize_lcov(report))

    def test_evaluator_fails_missing_or_regressed_metric(self):
        candidate = policy()
        result = self.runner.evaluate(candidate, {"api-runtime": {"lines": 48}})
        self.assertEqual("failed", result["status"])
        self.assertTrue(any("49" in finding for finding in result["findings"]))

    def test_changed_line_parser_and_floor(self):
        diff = "+++ b/api/main.py\n@@ -4,0 +5,3 @@\n+one\n+two\n+three\n"
        changed = self.runner.parse_changed_lines(diff)
        self.assertEqual({"api/main.py": {5, 6, 7}}, changed)
        result = self.runner.changed_line_result(changed, [{"api/main.py": {5: True, 6: True, 7: False}}], 90)
        self.assertEqual("failed", result["status"])
        self.assertEqual(66.67, result["percent"])
        self.assertEqual([7], result["files"]["api/main.py"]["missing"])

    def test_native_coverage_is_run_bound_and_does_not_erase_unit_hits(self):
        from workspace_native_coverage import read_report, report_path, save_report

        with tempfile.TemporaryDirectory() as workdir:
            root = Path(workdir)
            filename = "api/tests/test_native.py"
            payload = json.dumps({"files": {f"/workspace/{filename}": {
                "executed_lines": [2], "missing_lines": [1], "summary": {"ignored": True},
            }}})
            with self.assertRaisesRegex(ValueError, "fixture_missing"):
                save_report(root, "12345-2", payload, ["api/tests/test_not_measured.py"])
            save_report(root, "12345-2", payload, [filename])
            with self.assertRaises(FileNotFoundError):
                read_report(root, "12345-1")
            with self.assertRaisesRegex(ValueError, "run_invalid"):
                report_path(root, "../stale")
            native = self.runner.python_line_map(read_report(root, "12345-2"), root)
            unit = {filename: {1: True, 2: False, 3: False}}
            result = self.runner.changed_line_result({filename: {1, 2, 3}}, [unit, native], 90)
            self.assertEqual(result["files"][filename], {"covered": 2, "executable": 3, "missing": [3]})

    def test_frozen_coverage_base_on_detached_ci_without_local_main(self):
        with tempfile.TemporaryDirectory() as workdir:
            root = Path(workdir)

            def git(*args, check=True):
                return subprocess.run(
                    ["git", *args], cwd=root, text=True, capture_output=True, check=check,
                )

            git("init", "--initial-branch=fixture")
            git("config", "user.name", "Coverage Fixture")
            git("config", "user.email", "coverage@example.invalid")
            git("commit", "--allow-empty", "-m", "base")
            base = git("rev-parse", "HEAD").stdout.strip()
            git("update-ref", "refs/remotes/origin/main", base)
            git("checkout", "--detach")
            git("commit", "--allow-empty", "-m", "candidate")
            self.assertEqual(128, git("merge-base", "main", "HEAD", check=False).returncode)
            self.assertEqual(base, self.runner.resolve_coverage_merge_base(root, base))
            with self.assertRaisesRegex(ValueError, "coverage_base_commit_invalid"):
                self.runner.resolve_coverage_merge_base(root, "refs/remotes/origin/main")
            with self.assertRaises(subprocess.CalledProcessError):
                self.runner.resolve_coverage_merge_base(root, "f" * 40)
            git("update-ref", "refs/heads/main", base)
            self.assertEqual(base, self.runner.resolve_coverage_merge_base(root, None))

    def test_changed_line_floor_is_not_applicable_without_executable_lines(self):
        result = self.runner.changed_line_result({"docs/readme.md": {1}}, [{}], 90)
        self.assertEqual("not_applicable", result["status"])


if __name__ == "__main__":
    unittest.main()
