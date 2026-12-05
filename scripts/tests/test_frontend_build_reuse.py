import io
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from scripts.python import frontend_build_reuse as reuse


class FrontendReuseTests(unittest.TestCase):
    def fixture(self, root):
        dist = root / "dist"
        (dist / "assets").mkdir(parents=True)
        (dist / "assets" / "app.js").write_text("export {};", encoding="utf-8")
        (dist / "index.html").write_text('<script type="module" src="/assets/app.js"></script>', encoding="utf-8")
        return dist

    def binding(self):
        binding = {"source": "a" * 40, "tree": "b" * 40, "run": 11, "attempt": 1}
        inputs = {"source": binding["source"], "tree": binding["tree"], "inputs": "sha256:" + "c" * 64,
                  "toolchain": "sha256:" + "d" * 64, "platform": "linux-x64", "trust": "untrusted-pr"}
        return binding, inputs

    def test_verified_bytes_are_used_by_both_checks_and_wrong_run_fails_closed(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            bundle = root / "bundle"
            binding, inputs = self.binding()
            with patch.object(reuse, "build_identity", return_value=(binding, inputs)):
                reuse.package(self.fixture(root), bundle)
                reuse.consume(bundle, "entrypoints")
                reuse.consume(bundle, "inventory")
                with patch.object(reuse, "build_identity", return_value=({**binding, "attempt": 2}, inputs)):
                    with self.assertRaisesRegex(ValueError, "incorrect-producer-run"):
                        reuse.consume(bundle, "entrypoints")
                (bundle / "frontend.tar.gz").write_bytes(b"changed")
                with self.assertRaisesRegex(ValueError, "digest-mismatch"):
                    reuse.consume(bundle, "inventory")

    def test_archive_paths_and_links_are_rejected_without_extracting(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            archive = root / "candidate.tar.gz"
            for name, msg in [("../outside", "archive-member-path"), ("assets/linked", "archive-invalid-member")]:
                with tarfile.open(archive, "w:gz") as stream:
                    item = tarfile.TarInfo(name)
                    if name.endswith("linked"):
                        item.type = tarfile.SYMTYPE
                        item.linkname = "index.html"
                    stream.addfile(item, io.BytesIO())
                with self.assertRaisesRegex(ValueError, msg):
                    reuse.inventory(archive)
            self.assertFalse((root / "outside").exists())

    def test_missing_vite_output_is_a_stable_non_path_error(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with patch.object(reuse, "build_identity", return_value=self.binding()):
                with self.assertRaisesRegex(ValueError, "^vite-output-missing$"):
                    reuse.package(root / "react-app/build", root / "bundle")

    def test_index_refs_must_exist(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            dist = self.fixture(root)
            (dist / "index.html").write_text('<script type="module" src="/assets/not-there.js"></script>')
            bundle = root / "bundle"
            with patch.object(reuse, "build_identity", return_value=self.binding()):
                reuse.package(dist, bundle)
                with self.assertRaisesRegex(ValueError, "missing-compiled-entrypoint"):
                    reuse.consume(bundle, "entrypoints")
