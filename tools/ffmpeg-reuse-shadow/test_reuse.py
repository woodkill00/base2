import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import reuse


class ShadowReuse(unittest.TestCase):
    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory()
        self.addCleanup(self.scratch.cleanup)
        root = Path(self.scratch.name)
        self.root = root
        self.cache = root / "cache"
        self.cache.mkdir(0o700)
        self.prepared = root / "prepared"
        self.prepared.mkdir()
        for name in reuse.LOCKS:
            (self.prepared / name).write_text("verified " + name)
        self.recipe = patch.object(reuse, "RECIPE", reuse.regular(self.prepared / "Dockerfile.candidate"))
        self.recipe.start()
        self.addCleanup(self.recipe.stop)
        self.toolchain = {"docker": "28.0.4", "buildx": "0.21.3", "builder": "docker",
                          "buildScriptTree": "a" * 40, "arch": "x86_64", "run": "445",
                          "attempt": "1", "boot": "b" * 36}
        self.write("toolchain.json", self.toolchain)
        self.write("apk-indexes.json", {"main": "c" * 64, "community": "d" * 64})
        self.source = root / "bin"
        self.source.mkdir()
        for name in reuse.BIN:
            (self.source / name).write_text("sample " + name)
        self.parity = root / "codec-parity.json"
        f = reuse.bins(self.source)
        self.receipt = {"recipeSha256": reuse.RECIPE, "builderVersionsSha256": f["versions.json"],
                        "staticXmlReceiptSha256": f["ffmpeg-static-xml.json"],
                        "linkedOriginsSha256": f["linked-origins.json"],
                        "binaries": {n: {"sha256": f[n]} for n in ("ffmpeg", "ffprobe")},
                        "linkReceiptsSha256": {n: f[n+".link.json"] for n in ("ffmpeg", "ffprobe")},
                        "loopbackHTTPS": "ca_verified", "loopbackSRT": "aes128_20_frames"}
        self.parity.write_text(json.dumps(self.receipt))

    def write(self, name, data):
        (self.prepared / name).write_bytes(reuse.packed(data))

    def seed(self):
        return reuse.record(self.cache, self.prepared, self.prepared, self.source, self.parity)

    def test_empty_then_exact_hit_preserves_bytes_without_mutating_source(self):
        out = self.root / "output"
        self.assertIsNone(reuse.restore(self.cache, self.prepared, out))
        self.assertFalse(out.exists())
        key = self.seed()
        self.assertEqual(key, reuse.restore(self.cache, self.prepared, out))
        self.assertEqual(reuse.bins(self.source), reuse.bins(out))
        self.assertEqual(0o700, (out / "ffmpeg").stat().st_mode & 0o777)
        (out / "ffmpeg").write_text("consumer modified copy")
        self.assertNotEqual(reuse.bins(self.source), reuse.bins(out))
        self.assertEqual(key, reuse.restore(self.cache, self.prepared, self.root / "second"))

    def test_apk_index_change_misses(self):
        self.seed()
        self.write("apk-indexes.json", {"main": "e" * 64, "community": "d" * 64})
        self.assertIsNone(reuse.restore(self.cache, self.prepared, self.root / "output"))

    def test_toolchain_and_runner_attempt_changes_miss(self):
        self.seed()
        for k, v in (("builder","other"), ("run","446"), ("attempt","2"),
                     ("boot","f"*36), ("buildScriptTree","0"*40)):
            with self.subTest(k=k):
                self.write("toolchain.json", self.toolchain | {k: v})
                self.assertIsNone(reuse.restore(self.cache, self.prepared, self.root / "output"))

    def test_context_and_signed_source_changes_miss(self):
        self.seed()
        for name in ("build-context.sha256", "signed-sources.sha256"):
            path = self.prepared / name
            original = path.read_bytes()
            path.write_bytes(b"changed")
            self.assertIsNone(reuse.restore(self.cache, self.prepared, self.root / "output"))
            path.write_bytes(original)

    def test_mismatch_recipe_or_incomplete_input_rejects(self):
        self.seed()
        (self.prepared / "Dockerfile.candidate").write_text("unreviewed recipe")
        with self.assertRaises(ValueError):
            reuse.restore(self.cache, self.prepared, self.root / "output")

    def test_tampered_and_symlink_cache_members_reject_before_restore(self):
        key = self.seed()
        victim = self.cache / key / "export/ffmpeg"
        victim.write_text("tampered")
        with self.assertRaises(ValueError):
            reuse.restore(self.cache, self.prepared, self.root / "output")
        victim.unlink()
        victim.symlink_to(self.source / "ffmpeg")
        with self.assertRaises(OSError):
            reuse.restore(self.cache, self.prepared, self.root / "output")
        self.assertFalse((self.root / "output").exists())

    def test_bad_runtime_parity_rejected_without_record(self):
        self.receipt["binaries"]["ffmpeg"]["sha256"] = "0" * 64
        self.parity.write_text(json.dumps(self.receipt))
        with self.assertRaises(ValueError):
            self.seed()
        self.assertFalse(list(self.cache.iterdir()))

    def test_existing_consumer_directory_not_changed(self):
        self.seed()
        out = self.root / "output"
        out.mkdir()
        (out / "keep").write_text("unchanged")
        with self.assertRaises(ValueError):
            reuse.restore(self.cache, self.prepared, out)
        self.assertEqual(["keep"], [p.name for p in out.iterdir()])

    def test_public_or_symlink_root_is_rejected(self):
        self.cache.chmod(0o755)
        with self.assertRaises(ValueError):
            self.seed()
        self.cache.chmod(0o700)
        link = self.root / "link"
        link.symlink_to(self.cache, target_is_directory=True)
        with self.assertRaises(ValueError):
            reuse.restore(link, self.prepared, self.root / "output")
