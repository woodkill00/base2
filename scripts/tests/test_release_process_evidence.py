import copy
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

from scripts.python import release_process_evidence as contract


class ReleaseProcessTests(unittest.TestCase):
    binding = contract.identity("a" * 40, "b" * 40, 273, 1)

    def test_canary_runs_real_child_processes_and_never_exposes_output(self):
        with tempfile.TemporaryDirectory() as work:
            contract.canary(self.binding, Path(work))
            text = (Path(work) / "release-process-canary.json").read_text()
        self.assertNotIn("SYNTHETIC_PRIVATE_MARKER", text)
        report = json.loads(text)
        self.assertEqual(report["requiredFailures"]["unobserved"], "missing-evidence")
        self.assertEqual(report["requiredFailures"]["never-started"], "never-started")
        self.assertEqual(report["stages"][1]["exitCode"], 19)
        self.assertEqual(report["stages"][2]["exitCode"], 124)

    def test_rejects_false_green_and_wrong_attempt(self):
        blocked = contract.observation(self.binding, "child", "blocked", dependency="parent")
        red = contract.run_stage(self.binding, "parent", "fixture", [sys.executable, "-c", "raise SystemExit(3)"], 3)
        self.assertEqual(contract.required_failures(self.binding, ["parent", "child"], [red, blocked]),
                         {"parent": "failed", "child": "blocked"})
        for patch in ({"state": "passed"}, {"attempt": 2}, {"rawStderr": "private"}):
            with self.assertRaises(ValueError):
                contract.required_failures(self.binding, ["parent"], [{**red, **patch}])
        with self.assertRaises(ValueError):
            contract.required_failures(self.binding, ["parent"], [red, copy.copy(red)])
        child = contract.run_stage(self.binding, "child", "fixture", [sys.executable, "-c", "pass"], 3,
                                   dependency="parent")
        self.assertEqual(contract.required_failures(self.binding, ["child"], [red, child]), {"child": "blocked"})
        self.assertEqual(contract.required_failures(self.binding, ["child"], [child]), {"child": "blocked"})
        with self.assertRaisesRegex(ValueError, "dependency-cycle"):
            contract.required_failures(self.binding, ["child"], [{**child, "dependency": "child"}])

    def test_build_reuse_rejects_changed_inputs_trust_or_bytes(self):
        with tempfile.TemporaryDirectory() as work:
            result = Path(work) / "output"
            result.write_bytes(b"candidate")
            digest = "sha256:" + hashlib.sha256(result.read_bytes()).hexdigest()
            expected = {
                "source": "a" * 40, "tree": "b" * 40, "inputs": "sha256:" + "c" * 64,
                "toolchain": "sha256:" + "d" * 64, "platform": "linux-amd64", "trust": "trusted-branch",
            }
            actual = {**expected, "artifactDigest": digest}
            self.assertEqual(contract.validate_build(expected, actual, result), digest)
            for changed in ({"trust": "untrusted-pr"}, {"inputs": "sha256:" + "f" * 64}):
                with self.assertRaisesRegex(ValueError, "build-inputs-changed"):
                    contract.validate_build(expected, {**actual, **changed}, result)
            result.write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "build-artifact-digest-mismatch"):
                contract.validate_build(expected, actual, result)


if __name__ == "__main__":
    unittest.main()
