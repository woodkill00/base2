import copy
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import matrix_receipt as m


def fixture(lane):
    rows = [dict(title=title, file="e2e/" + lane + "/" + lane + "-release.spec.ts",
                 tests=[dict(projectName=project, status="expected" if status == "passed" else "skipped",
                             results=[dict(status=status, workerIndex=0)])])
            for (title, project), status in sorted(m.expected(lane).items())]
    passed = list(m.expected(lane).values()).count("passed")
    return {"suites": [{"specs": rows}], "errors": [],
            "stats": {"expected": passed, "skipped": len(rows)-passed, "unexpected": 0, "flaky": 0}}


class MatrixReceiptTests(unittest.TestCase):
    def test_reviewed_full_lane_counts_and_deliberate_skips(self):
        for lane, pairs in {"workspace": (42, 18), "media": (24, 12)}.items():
            out = m.validate(lane, fixture(lane))
            self.assertEqual(pairs, (out["executedPassed"], out["declaredSkipped"]))

    def test_missing_duplicate_and_unstarted_pass_are_rejected(self):
        base = fixture("workspace")
        for mode in ("missing", "duplicate", "no worker", "did not run", "unexpected skip"):
            with self.subTest(mode=mode):
                candidate = copy.deepcopy(base)
                rows = candidate["suites"][0]["specs"]
                if mode == "missing":
                    rows.pop()
                elif mode == "duplicate":
                    rows.append(copy.deepcopy(rows[0]))
                else:
                    first = next(row for row in rows if row["tests"][0]["results"][0]["status"] == "passed")
                    if mode == "no worker":
                        first["tests"][0]["results"][0]["workerIndex"] = -1
                    elif mode == "did not run":
                        first["tests"][0]["results"] = []
                    else:
                        first["tests"][0]["results"][0]["status"] = "skipped"
                with self.assertRaises(ValueError):
                    m.validate("workspace", candidate)

    def test_native_failure_retry_and_wrong_media_spec_are_not_green(self):
        for mode in ("failed", "retry", "foreign", "unexpected stat"):
            with self.subTest(mode=mode):
                candidate = fixture("media")
                spec = candidate["suites"][0]["specs"][0]
                if mode == "failed":
                    spec["tests"][0]["results"][0]["status"] = "failed"
                elif mode == "retry":
                    spec["tests"][0]["results"].append({"status": "passed", "workerIndex": 1})
                elif mode == "foreign":
                    spec["file"] = "other.spec.ts"
                else:
                    candidate["stats"]["unexpected"] = 1
                with self.assertRaises(ValueError):
                    m.validate("media", candidate)

    def test_known_contract_blob_drift_fails_before_browsers(self):
        with patch.object(m, "command", side_effect=["false", "0"*40]):
            with self.assertRaisesRegex(ValueError, "contract-changed"):
                m.preflight()

    def test_opt_in_obeys_cheap_preflight_before_any_build(self):
        root = Path(__file__).parent
        with tempfile.TemporaryDirectory() as state:
            path = Path(state)
            for name in ("python3", "bash"):
                tool = path / name
                tool.write_text("#!/bin/sh\nprintf '%s\\n' \"$*\" >> \"$CALLS\"\n" +
                                ('exit "$PRECHECK_CODE"\n' if name == "python3" else 'exit "$PREVIEW_CODE"\n'))
                tool.chmod(0o700)
            calls = path / "calls"
            head, base = "a"*40, "b"*40
            env = {**os.environ, "PATH": str(path), "CALLS": str(calls), "GITHUB_SHA": head,
                   "PRECHECK_CODE": "1", "PREVIEW_CODE": "0"}
            args = [shutil.which("bash"), str(root / "run.sh"), head, base, "/pinned/python"]
            result = subprocess.run(args, env=env, text=True, capture_output=True, timeout=5)
            self.assertNotEqual(0, result.returncode)
            self.assertIn("blocked-by-cheap-preflight", result.stderr)
            self.assertEqual(1, len(calls.read_text().splitlines()))
            calls.unlink()
            env.update(PRECHECK_CODE="0", PREVIEW_CODE="9")
            result = subprocess.run(args, env=env, text=True, capture_output=True, timeout=5)
            self.assertEqual(9, result.returncode)
            self.assertEqual(2, len(calls.read_text().splitlines()))
            self.assertIn("--shared-only", calls.read_text())
