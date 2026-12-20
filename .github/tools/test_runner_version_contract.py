import tempfile
import unittest
from pathlib import Path

from runner_version_contract import check


class RunnerVersionTest(unittest.TestCase):
    def validate(self, payload, name="test.yml"):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / name).write_text(payload)
            return check(root)

    def test_pinned(self):
        self.assertFalse(self.validate("jobs: {a: {runs-on: ubuntu-24.04}}"))
        self.assertFalse(self.validate("jobs: {sbom-scan: {runs-on: ubuntu-26.04}}", "security.yml"))

    def test_rejections(self):
        for runner in ("ubuntu-latest", "windows-latest", "ubuntu-26.04",
                       "${{ matrix.os }}", "[self-hosted, linux]", "{group: production}"):
            with self.subTest(runner=runner):
                self.assertTrue(self.validate(f"jobs:\n  a:\n    runs-on: {runner}\n"))
        self.assertTrue(self.validate("jobs: {a: {uses: org/repo/workflow@main}}"))
        self.assertTrue(self.validate("jobs: {a: {runs-on: ubuntu-latest, runs-on: ubuntu-24.04}}"))
        self.assertTrue(self.validate("jobs: {a: {<<: {runs-on: ubuntu-24.04}}}"))
        self.assertTrue(self.validate("jobs: {}"))
