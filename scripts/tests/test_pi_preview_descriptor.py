import hashlib
import io
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from scripts.python.pi_preview_descriptor import issue, verify, stage


class DescriptorTests(unittest.TestCase):
    def setUp(self):
        self.key = Ed25519PrivateKey.generate()
        self.data = b'fixture'
        self.claims = dict(source='a'*40, tree='b'*40, site='ember-studio',
                           profile_sha256='c'*64, manifest_sha256='d'*64,
                           payload_sha256=hashlib.sha256(self.data).hexdigest(),
                           size=len(self.data), issued=100, expires=160)
        self.bundle = issue(self.claims, self.key)
        self.options = dict(public_key=self.key.public_key(), now=110,
                            expected=self.claims, artifact_digest=hashlib.sha256(self.bundle).hexdigest())

    def test_round_trip(self):
        self.assertEqual(verify(self.bundle, **self.options), self.claims)
        self.assertLess(len(self.bundle), 16384)
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'site.tar'
            stage(self.bundle, io.BytesIO(self.data), destination=path, **self.options)
            self.assertEqual(path.read_bytes(), self.data)

    def test_invalid(self):
        with self.assertRaises(ValueError):
            issue(self.claims, self.key.public_key())
        for changes in (dict(site='unknown'), dict(size=True), dict(size=2**30+1),
                        dict(source='a'*41), dict(expires=3701), dict(issued=-1),
                        dict(expires=100), dict(extra='x'), dict(profile_sha256='x'*64)):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                issue(self.claims | changes, self.key)

    def test_reject(self):
        for changes in (dict(now=160), dict(now=99), dict(now=True),
                        dict(public_key=Ed25519PrivateKey.generate().public_key()),
                        dict(artifact_digest='0'*64),
                        dict(expected=self.claims | dict(site='base2-obsidian'))):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                verify(self.bundle, **(self.options | changes))
        for raw in (b'{}', self.bundle + b' ', b'x'*16385,
                    self.bundle.replace(b'"sig":"', b'"sig":"X')):
            with self.assertRaises(ValueError):
                verify(raw, **(self.options | dict(artifact_digest=hashlib.sha256(raw).hexdigest())))
