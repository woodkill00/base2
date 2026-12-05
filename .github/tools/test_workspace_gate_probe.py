"""Focused measurement plumbing without launching browsers in the contract job."""
from __future__ import annotations

import sys
import unittest

from workspace_gate_probe import EXPECTED, measure, output_counts


class WorkspaceGateProbeTest(unittest.TestCase):
    def test_reporter_totals_require_unique_terminal_lines(self):
        output = b"\x1b[2K  18 skipped\n  42 passed (4.7m)\n"
        self.assertEqual(output_counts(output), EXPECTED)
        self.assertEqual(output_counts(output + b"  42 passed\n"), {})
        self.assertNotEqual(output_counts(output + b"  1 failed\n"), EXPECTED)
        self.assertNotEqual(output_counts(b"[60/60] 42 passed\n"), EXPECTED)

    def test_probe_returns_timeout_without_losing_partial_stdout(self):
        code, raw, elapsed = measure(1, [sys.executable, "-c",
            "import time; print('fixture marker', flush=True); time.sleep(20)"])
        self.assertIsNone(code)
        self.assertIn(b"fixture marker", raw)
        self.assertGreaterEqual(elapsed, 1)
        self.assertLess(elapsed, 8)

    def test_probe_does_not_convert_nonzero_exit_to_success(self):
        code, raw, _ = measure(10, [sys.executable, "-c", "print('failure'); raise SystemExit(17)"])
        self.assertEqual(code, 17)
        self.assertEqual(raw.strip(), b"failure")


if __name__ == "__main__":
    unittest.main()
