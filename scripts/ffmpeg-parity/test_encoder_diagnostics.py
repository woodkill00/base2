import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from encoder_diagnostics import Trace, EncoderFailure, project
from parity_validator import encoder_output


class EncoderDiagnosticTests(unittest.TestCase):
    def test_exact_error_is_preserved_without_private_tokens(self):
        data = project(b"[libshine @ 0x1234] Unknown encoder 'libshine'\n"
                       b"private-token https://user:pass@example.test\n"
                       b"Unknown encoder 'private-token'\n")
        self.assertEqual(data["safeErrorLines"], ["Unknown encoder 'libshine'"])
        self.assertEqual(data["errorClasses"], ["encoder_unavailable"])
        self.assertEqual(data["unclassifiedLineCount"], 2)
        self.assertNotIn("private-token", json.dumps(data))

    def test_unrecognized_and_oversized_output(self):
        data = project(b"x" * 20_000)
        self.assertTrue(data["stderrTruncated"])
        self.assertEqual(data["stderrBytes"], 20_000)
        self.assertEqual(data["safeErrorLines"], [])

    def test_exit_code_fixture_arguments_and_local_private_capture(self):
        with TemporaryDirectory() as root:
            root = Path(root)
            (root / "private").mkdir(mode=0o700)
            trace = Trace(root / "receipt.json", root / "private")
            trace.env = None
            with self.assertRaises(EncoderFailure):
                trace.run("shine.mp3-candidate-encode", ("candidate-ffmpeg", "/bin/sh"),
                          ["-c", "printf '%s\\n' 'Header missing' '[untrusted private]' >&2; exit 17"],
                          root, "shine.mp3")
            row = json.loads(trace.path.read_text())["steps"][0]
            self.assertEqual((row["status"], row["exitCode"], row["safeErrorLines"]),
                             ("failed", 17, ["Header missing"]))
            raw = root / "private" / "shine.mp3-candidate-encode.stderr"
            self.assertEqual(raw.stat().st_mode & 0o777, 0o600)
            self.assertIn(b"[untrusted private]", raw.read_bytes())

    def test_timeout_is_not_a_generic_exit(self):
        with TemporaryDirectory() as root:
            trace = Trace(Path(root) / "receipt.json")
            trace.env = None
            with self.assertRaises(EncoderFailure):
                trace.run("rav1e.ivf-candidate-encode", ("candidate-ffmpeg", "/bin/sleep"),
                          ["2"], Path(root), "rav1e.ivf", timeout=0.05)
            self.assertEqual(trace.steps[0]["reason"], "timeout")
            self.assertIsNone(trace.steps[0]["exitCode"])

    def test_failure_blocks_dependent_checks_only(self):
        with TemporaryDirectory() as root:
            trace = Trace(Path(root) / "receipt.json")
            calls = []
            def fixture_command(stage, role, tokens, *args):
                calls.append(stage)
                if stage == "shine.mp3-candidate-encode":
                    row = trace.begin(stage)
                    trace.failure(row, "nonzero_exit", b"Header missing", 1)
                return json.dumps({"streams": [{
                    "codec_name": "av1", "width": 64, "height": 64, "pix_fmt": "yuv420p",
                    "nb_read_frames": "4"}]}).encode()
            with patch.object(trace, "run", side_effect=fixture_command):
                with self.assertRaises(EncoderFailure):
                    encoder_output(Path("/candidate"), Path("/usr/bin/ffmpeg"), Path(root), trace)
            blocked = [row["step"] for row in trace.steps if row["status"] == "blocked"]
            self.assertEqual(len(blocked), 3)
            self.assertTrue(all(name.startswith("shine.mp3-") for name in blocked))
            self.assertIn("rav1e.ivf-independent-decode", calls)


if __name__ == "__main__":
    unittest.main()
