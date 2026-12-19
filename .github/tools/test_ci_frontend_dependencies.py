import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).with_name("ci_frontend_dependencies.py")


class Dependencies(unittest.TestCase):
    def test_multiline_unstructured_failure_preserves_exit_and_stops_following_stage(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            npm = d / "npm"
            npm.write_text("#!/bin/sh\nprintf '%s\\n' 'debug token=forbidden-private' >&2\nprintf '%s\\n' 'TypeError:' 'Cannot read properties of undefined' >&2\nexit 37\n")
            npm.chmod(0o700)
            env = dict(os.environ, PATH=f"{d}:{os.environ['PATH']}")
            receipt = d / "receipt.json"
            result = subprocess.run(
                ["bash", "-e", "-c", '"$1" "$2" --receipt "$3"; touch "$4"',
                 "_", sys.executable, str(SCRIPT), str(receipt), str(d / "browser-started")],
                env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode, 37)
            self.assertIn("npm-internal-type-error", result.stdout)
            self.assertNotIn("forbidden-private", result.stdout)
            self.assertFalse((d / "browser-started").exists())
            self.assertEqual(json.loads(receipt.read_text())["exit"], 37)
            # Simulate a reporting failure without rerunning an actual install.
            blocked = subprocess.run([sys.executable,str(SCRIPT),"--receipt",str(receipt)],
                                     env=env,capture_output=True,text=True)
            self.assertEqual(blocked.returncode, 37)
            self.assertIn("original npm result is in the job log",blocked.stdout)
            self.assertIn("npm-internal-type-error",blocked.stdout)
