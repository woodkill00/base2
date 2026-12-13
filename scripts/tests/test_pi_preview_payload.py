"""Only synthetic streams, no remote source."""
import hashlib
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from scripts.python.pi_preview_payload import verify_payload


class PayloadTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root / 'site.tar'
        self.data = b'approved bytes'
        self.sha = hashlib.sha256(self.data).hexdigest()

    def stage(self, stream, size=None, digest=None):
        return verify_payload(stream, expected_size=len(self.data) if size is None else size,
                              expected_sha256=self.sha if digest is None else digest,
                              destination=self.path)

    def test_bounded_reads_and_private_publication(self):
        data = b'x' * (2**21 + 17)
        source = io.BytesIO(data)

        def read(limit):
            self.assertFalse(self.path.exists())
            self.assertTrue(0 < limit <= 2**20)
            return source.read(min(limit, 400001))

        digest = hashlib.sha256(data).hexdigest()
        self.assertEqual(self.stage(Mock(read=read), len(data), digest), digest)
        self.assertEqual(self.path.read_bytes(), data)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(list(self.root.iterdir()), [self.path])

    def test_invalid_metadata_never_reads(self):
        stream = Mock()
        for size, digest in [(True, self.sha), (0, self.sha), (-1, self.sha),
                             (2**30 + 1, self.sha), (5, self.sha.upper()),
                             (5, 42), (5, self.sha + '\n')]:
            with self.subTest(size=size), self.assertRaises(ValueError):
                self.stage(stream, size, digest)
        stream.read.assert_not_called()
        self.assertEqual(list(self.root.iterdir()), [])

    def test_bad_stream_never_published(self):
        for data in (b'', self.data[:-1], self.data + b'X', self.data[::-1]):
            with self.subTest(length=len(data)), self.assertRaises(ValueError):
                self.stage(io.BytesIO(data))
            self.assertEqual(list(self.root.iterdir()), [])
        for response in (None, 'text', self.data + b'X'):
            with self.assertRaises(ValueError):
                self.stage(Mock(read=Mock(return_value=response)))
        with self.assertRaises(ValueError):
            self.stage(Mock(read=Mock(side_effect=[self.data, None])))
        self.assertEqual(list(self.root.iterdir()), [])

    def test_cleanup_on_io_failure(self):
        with self.assertRaises(OSError):
            self.stage(Mock(read=Mock(side_effect=[b'a', OSError()])))
        with patch.object(os, 'fsync', side_effect=OSError()), self.assertRaises(OSError):
            self.stage(io.BytesIO(self.data))
        self.assertEqual(list(self.root.iterdir()), [])

    def test_existing_file_and_symlink_preserved(self):
        self.path.write_bytes(b'keep')
        with self.assertRaises(FileExistsError):
            self.stage(io.BytesIO(self.data))
        self.assertEqual(self.path.read_bytes(), b'keep')
        self.path.unlink()
        self.path.symlink_to('absent')
        with self.assertRaises(FileExistsError):
            self.stage(io.BytesIO(self.data))
        self.assertTrue(self.path.is_symlink())
        self.assertEqual(list(self.root.iterdir()), [self.path])

    def test_shared_and_symlink_directory_refused(self):
        self.root.chmod(0o755)
        with self.assertRaises(ValueError):
            self.stage(io.BytesIO(self.data))
        self.root.chmod(0o700)
        (self.root / 'alias').symlink_to(self.root)
        self.path = self.root / 'alias' / 'site.tar'
        with self.assertRaises(OSError):
            self.stage(io.BytesIO(self.data))
        self.assertFalse(self.path.exists())
