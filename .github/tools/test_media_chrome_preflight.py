import hashlib
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import media_chrome_preflight as p


class PackageTests(unittest.TestCase):
    def test_exact_bytes_and_fail_closed_variants(self):
        raw = b"authenticated test fixture"
        sha = hashlib.sha256(raw).hexdigest()
        destination = io.BytesIO()
        self.assertEqual(p.verify_bytes(io.BytesIO(raw), destination, len(raw), sha), sha)
        self.assertEqual(destination.getvalue(), raw)
        for candidate, reason in [(raw[:-1], "pin-mismatch"), (raw + b"a", "oversize"),
                                  (b"!" + raw[1:], "pin-mismatch")]:
            with self.subTest(reason=reason), self.assertRaises(p.PreflightError) as got:
                p.verify_bytes(io.BytesIO(candidate), io.BytesIO(), len(raw), sha)
            self.assertEqual(got.exception.record["reason"], reason)

    def test_metadata_checks_all_three_identity_fields(self):
        with patch.object(p.subprocess, "check_output", side_effect=["google-chrome-stable", p.VERSION, "amd64"]) as call:
            p.verify_identity(Path("/runner/chrome.part"))
        self.assertEqual([c.args[0][-1] for c in call.call_args_list], ["Package", "Version", "Architecture"])
        with patch.object(p.subprocess, "check_output", side_effect=["google-chrome-stable", p.VERSION, "arm64"]):
            with self.assertRaises(p.PreflightError) as got:
                p.verify_identity(Path("/runner/chrome.part"))
        self.assertEqual(got.exception.record["field"], "Architecture")

    def test_refuses_stale_staging_without_network(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "base2-media-chrome").mkdir()
            with patch.object(p.urllib.request, "build_opener") as network:
                with self.assertRaises(p.PreflightError):
                    p.provision(root)
            network.assert_not_called()


if __name__ == "__main__":
    unittest.main()
