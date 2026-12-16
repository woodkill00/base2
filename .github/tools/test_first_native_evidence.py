import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import run_evidence as evidence

HEADER = "  1) [chromium] › e2e/workspace/workspace-release.spec.ts:91:2 › private test title"


class NativeTests(unittest.TestCase):
    def packet(self, body, *, exits=7, broken=False, timeout=5):
        stream = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp:
            child = f"print({HEADER!r}, flush=True); print({body!r}, flush=True); "
            child += "import time; time.sleep(20)" if timeout == 1 else f"raise SystemExit({exits})"
            with contextlib.redirect_stdout(stream):
                if broken:
                    with patch.object(evidence, "write", side_effect=OSError):
                        code = evidence.execute(Path(tmp), 5, [sys.executable, "-c", child], timeout, "frontend")
                else:
                    code = evidence.execute(Path(tmp), 5, [sys.executable, "-c", child], timeout, "frontend")
        self.assertNotIn("private test title", stream.getvalue())
        packets = [json.loads(l.split(" ", 1)[1]) for l in stream.getvalue().splitlines() if l.startswith("base2-first-native ")]
        return code, packets

    def test_matching_frames_do_not_override_assertion(self):
        code, rows = self.packet("2 diagnostic frames matched\nError: toHaveScreenshot: screenshot mismatch")
        self.assertEqual(code, 7)
        self.assertEqual(rows[0]["cause"], "still-image-assertion")
        self.assertEqual(rows[0]["nativeExit"], 7)
        self.assertEqual(rows[0]["case"], {"browser":"chromium","line":91})

    def test_stale_reference_and_receipt_write_failure(self):
        code, rows = self.packet("all diagnostic frames matched\nReceived: invalid-reference-set", broken=True)
        self.assertEqual(code, 7)
        self.assertEqual(rows[0]["cause"], "sequence-binding")

    def test_matching_frames_alone_are_not_a_cause(self):
        _, rows = self.packet("3 diagnostic frames matched")
        self.assertEqual(rows[0]["cause"], "unclassified")

    def test_diagnostic_budget_separate(self):
        _, rows = self.packet("sequence comparison budget exceeded")
        self.assertEqual(rows[0]["cause"], "sequence-diagnostic")

    def test_timeout_reports_real_signal_exit(self):
        code, rows = self.packet("private diagnostic unmatched", timeout=1)
        self.assertEqual(code, 124)
        self.assertEqual(rows[0]["cause"], "timed_out")
        self.assertLess(rows[0]["nativeExit"], 0)

    def test_pass_does_not_emit_failure(self):
        self.assertEqual(self.packet("snapshot mismatch in fixture text", exits=0), (0, []))


if __name__ == "__main__":
    unittest.main()
