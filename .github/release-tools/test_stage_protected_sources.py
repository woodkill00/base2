import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

from stage_protected_sources import PLANS, Rejected, read_sources, stage


class StagingTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.repo = self.root / "src"
        self.repo.mkdir()
        self.git("init", "-q")
        self.git("config", "user.email", "fixture@example.invalid")
        self.git("config", "user.name", "Base2 fixture")
        self.tools = self.repo / ".github/release-tools"
        self.tools.mkdir(parents=True)
        self.launcher = self.tools / "media-native-launcher"
        for name, (mode, _) in PLANS.items():
            (self.tools / name).write_text("protected " + name)
            os.chmod(self.tools / name, 0o755 if mode == "100755" else 0o644)
        self.base = self.commit()

    def git(self, *args):
        return subprocess.check_output(["git", "-C", self.repo, *args], text=True).strip()

    def commit(self):
        self.git("add", ".")
        self.git("commit", "-qm", "fixture")
        return self.git("rev-parse", "HEAD")

    def test_uses_base_not_candidate_or_working_bytes(self):
        self.launcher.write_text("candidate")
        self.commit()
        self.launcher.write_text("uncommitted")
        out = self.root / "out"
        receipt = stage(self.repo, self.base, out)
        self.assertEqual(receipt["base"], self.base)
        self.assertEqual(set(receipt["sha256"]), set(PLANS))
        self.assertTrue((out / self.launcher.name).read_text().startswith("protected "))
        self.assertEqual(stat.S_IMODE(out.stat().st_mode), 0o700)

    def test_rejects_symbolic_ref_and_tree(self):
        for sha in ("HEAD", self.git("rev-parse", "HEAD^{tree}")):
            with self.assertRaises(Rejected):
                read_sources(self.repo, sha)

    def test_rejects_symlink_and_missing(self):
        self.launcher.unlink()
        self.launcher.symlink_to("media-native-guard.cjs")
        out = self.root / "out"
        with self.assertRaisesRegex(Rejected, "wrong-mode"):
            stage(self.repo, self.commit(), out)
        self.assertFalse(out.exists())
        self.launcher.unlink()
        with self.assertRaisesRegex(Rejected, "wrong-mode"):
            read_sources(self.repo, self.commit())

    def test_rejects_oversized_before_staging(self):
        self.launcher.write_bytes(b"x" * (64 * 1024 + 1))
        with self.assertRaisesRegex(Rejected, "size-invalid"):
            read_sources(self.repo, self.commit())

    def test_rejects_existing_output_symlink(self):
        target = self.root / "target"
        target.mkdir()
        out = self.root / "out"
        out.symlink_to(target, target_is_directory=True)
        with self.assertRaises(FileExistsError):
            stage(self.repo, self.base, out)
        self.assertEqual(list(target.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
