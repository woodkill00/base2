"""Verify the shadow lane can reuse a genuinely packaged earlier build."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
ADAPTER = ROOT / ".github/tools/reuse_frontend_producer.sh"


class ReuseProducerTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.local = Path(scratch.name)
        dist = self.local / "dist"
        (dist / "assets").mkdir(parents=True)
        (dist / "assets/app.js").write_text("export {};\n", encoding="utf-8")
        (dist / "index.html").write_text(
            '<script type="module" src="/assets/app.js"></script>', encoding="utf-8",
        )
        self.bundle = self.local / "bundle"
        self.env = {**os.environ, "GITHUB_RUN_ID": "442", "GITHUB_RUN_ATTEMPT": "1",
                    "RUNNER_ARCH": "X64", "ImageOS": "test-os", "ImageVersion": "test-image"}
        result = subprocess.run(
            [sys.executable, "-m", "scripts.python.frontend_build_reuse", "package",
             str(dist), str(self.bundle)], cwd=ROOT, env=self.env, text=True, capture_output=True,
        )
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.env.update(
            GITHUB_RUN_ATTEMPT="2", BASE2_PRODUCER_ATTEMPT="1",
            BASE2_PRODUCER_ARTIFACT_ID="1537", BASE2_PRODUCER_ARTIFACT_DIGEST="a" * 64,
            BASE2_PRODUCER_BUNDLE_SHA=self.digest("frontend.tar.gz"),
            BASE2_PRODUCER_RECEIPT_SHA=self.digest("build.json"),
        )

    def digest(self, name):
        return hashlib.sha256((self.bundle / name).read_bytes()).hexdigest()

    def verify(self, *args):
        return subprocess.run(["bash", str(ADAPTER), *args], cwd=ROOT, env=self.env,
                              text=True, capture_output=True)

    def test_attempt_two_reuses_attempt_one_archive_for_both_consumers(self):
        self.assertIn("producer attempt 1, consumer attempt 2", self.verify("--validate").stdout)
        for stage in ("entrypoints", "inventory"):
            result = self.verify(str(self.bundle), stage)
            self.assertEqual(0, result.returncode, result.stdout + result.stderr)
            self.assertIn("same immutable build", result.stdout)
        self.assertEqual("2", self.env["GITHUB_RUN_ATTEMPT"])

    def test_missing_or_future_producer_is_not_a_build(self):
        for value in ("", "3", "02", "1x"):
            self.env["BASE2_PRODUCER_ATTEMPT"] = value
            self.assertNotEqual(0, self.verify("--validate").returncode)

    def test_missing_provider_digest_blocks_download(self):
        self.env["BASE2_PRODUCER_ARTIFACT_DIGEST"] = ""
        self.assertNotEqual(0, self.verify("--validate").returncode)

    def test_tampered_archive_and_tampered_receipt_are_rejected(self):
        for name in ("frontend.tar.gz", "build.json"):
            p = self.bundle / name
            original = p.read_bytes()
            p.write_bytes(original + b"changed")
            result = self.verify(str(self.bundle), "entrypoints")
            self.assertNotEqual(0, result.returncode)
            self.assertIn("downloaded build bytes differ from producer", result.stderr)
            p.write_bytes(original)

    def test_wrong_run_source_and_toolchain_remain_rejected_by_native_consumer(self):
        for name, value in (("GITHUB_RUN_ID", "443"), ("ImageVersion", "other-image")):
            old = self.env[name]
            self.env[name] = value
            result = self.verify(str(self.bundle), "inventory")
            self.assertNotEqual(0, result.returncode)
            self.env[name] = old
        record = self.bundle / "build.json"
        data = json.loads(record.read_text())
        data["binding"]["source"] = "0" * 40
        record.write_text(json.dumps(data), encoding="utf-8")
        self.env["BASE2_PRODUCER_RECEIPT_SHA"] = self.digest("build.json")
        self.assertNotEqual(0, self.verify(str(self.bundle), "inventory").returncode)

    def test_oversized_receipt_is_refused_before_reading(self):
        with (self.bundle / "build.json").open("r+b") as out:
            out.truncate(1048577)
        result = self.verify(str(self.bundle), "inventory")
        self.assertNotEqual(0, result.returncode)
        self.assertIn("exceeds the validation budget", result.stderr)
