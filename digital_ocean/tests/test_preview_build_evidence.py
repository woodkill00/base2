"""Offline fault injection. No SSH, Docker, or cloud account required."""

import io
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from digital_ocean.scripts.python import preview_build_evidence as logs
from digital_ocean.scripts.python.full_preview_remote import (
    BOOTSTRAP_STAGES,
    FullPreviewRemoteError,
    FullPreviewSshBootstrap,
)
from digital_ocean.tests.test_full_preview_entrypoints import (
    application_inputs,
    private_file,
    remote_config,
)


class BuildEvidenceTests(TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(Path, "home", return_value=self.home))

    def evidence(self):
        return logs.Evidence("a" * 40, "b" * 64, BOOTSTRAP_STAGES, "c" * 64)

    def test_real_launcher_failure_survives_removing_build_directory(self):
        popen = subprocess.Popen
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            remote = FullPreviewSshBootstrap(
                known_hosts=work / "known_hosts",
                owner_cidr="8.8.8.8/32",
                operator_auth=private_file(work / "operator", "fixture"),
                flower_auth=private_file(work / "flower", "fixture"),
                **application_inputs(work),
            )

            def synthetic(argv, **kwargs):
                self.assertIn("BUILDKIT_PROGRESS=plain", argv[-1])
                script = """import sys
open('temporary-build','w').close()
print('full-preview-stage:compose-build',file=sys.stderr,flush=True)
print('#12 [api build 2/6] RUN TOKEN=private_demo',flush=True)
print('#12 ERROR: no space left on device https://user:private_demo@example.invalid',flush=True)
print('Authorization: Bearer private_demo',file=sys.stderr)
print('full-preview-stage-failed:compose-build exit=1',file=sys.stderr)
sys.exit(1)"""
                return popen([sys.executable, "-c", script], cwd=work, **kwargs)

            with (
                patch.object(
                    remote, "_run", return_value=subprocess.CompletedProcess([], 0, "", "")
                ),
                patch.object(subprocess, "Popen", side_effect=synthetic),
                patch("sys.stderr", new_callable=io.StringIO) as report,
                self.assertRaises(FullPreviewRemoteError) as failure,
            ):
                remote.deploy("8.8.8.8", remote_config(work))
            self.assertEqual(failure.exception.stage, "compose-build")
            self.assertTrue((work / "temporary-build").exists())
        self.assertFalse(work.exists())
        (path,) = self.home.rglob("*.jsonl")
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        text = path.read_text()
        rows = [json.loads(line) for line in text.splitlines()]
        self.assertEqual(rows[-1]["exit_code"], 1)
        self.assertEqual({r["stream"] for r in rows if "stream" in r}, {"stdout", "stderr"})
        for bad in ("private_demo", "Authorization", "example.invalid", "TOKEN="):
            self.assertNotIn(bad, text + report.getvalue() + str(failure.exception))
        for word in ("no space left on device", "api", "#12", path.name, "exit 1"):
            self.assertIn(word, report.getvalue())

    def test_timeout(self):
        e = self.evidence()
        with self.assertRaises(subprocess.TimeoutExpired):
            logs.run_bootstrap(
                [
                    sys.executable,
                    "-c",
                    "import time; print('#5 [api 1/2] RUN private_demo',flush=True); time.sleep(20)",
                ],
                2,
                e,
            )
        self.assertIn("api", e.path.read_text())
        self.assertNotIn("private_demo", e.path.read_text())
        self.assertIn("timeout", e.report())

    def test_unavailable_capture_does_not_hide_result(self):
        with patch.object(logs.os, "open", side_effect=OSError):
            e = self.evidence()
        result = logs.run_bootstrap([sys.executable, "-c", "print('receipt')"], 5, e)
        self.assertEqual(result.stdout.strip(), "receipt")
        self.assertIn("Capture failed", e.report())

    def test_truncation_and_interruption(self):
        e = self.evidence()
        e.feed("stdout", b"private" * 40000 + b"\n#3 [django 2/3] COPY private\n")
        self.assertIn("django", e.path.read_text())
        e.feed("stdout", b"#3 ERROR: permission denied")
        e.finish("interrupted")
        self.assertIn("interrupted", e.path.read_text())
        self.assertIn("permission denied", e.report())
        self.assertNotIn("private", e.path.read_text())
        self.assertIn("truncated", e.report())
