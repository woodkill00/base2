"""No new Git commits, persistent keys, network, or full checkout archive."""
import hashlib
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from scripts.python.pi_preview_descriptor import verify
from scripts.python.pi_preview_prepare import prepare


ROOT = Path(__file__).resolve().parents[2]


def git(*args):
    return subprocess.check_output(["git", "--no-optional-locks", *args], cwd=ROOT)


class PrepareTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "site.tar"
        self.source = git("rev-parse", "HEAD").decode().strip()
        self.tree = git("rev-parse", self.source + "^{tree}").decode().strip()
        self.key = Ed25519PrivateKey.generate()
        self.site = "base2-obsidian"
        member = "site_profiles/" + self.site + ".json"
        self.data = git("archive", "--format=tar", self.source, "--", member)
        self.path.write_bytes(self.data)
        self.options = dict(repo=ROOT, source=self.source, tree=self.tree, site=self.site,
                            profile_sha256=hashlib.sha256(git("show", self.source + ":" + member)).hexdigest(),
                            issued=100, expires=160, private_key=self.key)

    def test_bound_descriptor_verifies(self):
        digest = hashlib.sha256(self.data).hexdigest()
        with patch("scripts.python.pi_preview_prepare._export_digest", return_value=digest):
            claims, bundle = prepare(self.path, **self.options)
        self.assertEqual(claims["payload_sha256"], digest)
        self.assertEqual(claims["size"], len(self.data))
        self.assertEqual(claims, verify(bundle, public_key=self.key.public_key(), now=110,
                                      expected=claims, artifact_digest=hashlib.sha256(bundle).hexdigest()))

    def test_wrong_scope_fails_before_export(self):
        with patch("scripts.python.pi_preview_prepare._export_digest") as export:
            for change in (dict(source="b" * 40), dict(tree="c" * 40), dict(site="../outside"),
                           dict(profile_sha256="0" * 64), dict(site="ember-studio")):
                with self.subTest(change=change), self.assertRaises(ValueError):
                    prepare(self.path, **{**self.options, **change})
            self.path.write_bytes(b"not a git archive")
            with self.assertRaises(ValueError):
                prepare(self.path, **self.options)
            export.assert_not_called()

    def test_extra_bytes_with_matching_git_header_and_profile_are_rejected(self):
        self.path.write_bytes(self.data + b"changed")
        with patch("scripts.python.pi_preview_prepare._export_digest",
                   return_value=hashlib.sha256(self.data).hexdigest()):
            with self.assertRaisesRegex(ValueError, "canonical"):
                prepare(self.path, **self.options)
