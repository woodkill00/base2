import json
import tempfile
import unittest
from pathlib import Path

from api.services.media_inspector_backend import decoder_diagnostic, receive_diagnostic, selected_backend


class MediaInspectorBackendTests(unittest.TestCase):
    def test_defaults_and_exact_mediainfo(self):
        with tempfile.TemporaryDirectory() as d:
            lock = Path(d) / 'profile.json'
            self.assertEqual(selected_backend(lock), 'ffprobe')
            lock.write_text(json.dumps({'schemaVersion': 3}))
            self.assertEqual(selected_backend(lock), 'ffprobe')
            real_lock = Path(__file__).resolve().parents[1] / 'media-inspector-alpine-mediainfo.lock.json'
            candidate = json.loads(real_lock.read_text(encoding='utf-8'))
            self.assertEqual(selected_backend(real_lock), 'mediainfo')
            lock.write_text(json.dumps(candidate))
            self.assertEqual(selected_backend(lock), 'mediainfo')
            for bad in ({**candidate, 'ffmpeg': {}}, {**candidate, 'release': '3.24.4'},
                        {'schemaVersion': 4}, {'schemaVersion': 3, 'mediaInfo': {}},
                        {**candidate, 'extra': 'x' * 65536},
                        {**candidate, 'mediaInfo': {**candidate['mediaInfo'], 'librarySha256': '0' * 64}}):
                lock.write_text(json.dumps(bad))
                with self.subTest(keys=sorted(bad)), self.assertRaisesRegex(ValueError, 'media_backend_lock_invalid'):
                    selected_backend(lock)

    def test_diagnostics_never_copy_arbitrary_child_output(self):
        label = 'media_ogg_native_timeline_not_qualified'
        record = decoder_diagnostic(ValueError(label))
        self.assertEqual(receive_diagnostic(record), label)
        self.assertEqual(receive_diagnostic(decoder_diagnostic(ValueError('arbitrary content'))),
                         'media_decoder_unclassified')
        self.assertEqual(receive_diagnostic(decoder_diagnostic(OSError('arbitrary path'))),
                         'media_decoder_native_io')
        self.assertIsNone(receive_diagnostic(record + b'arbitrary\n'))
        self.assertIsNone(receive_diagnostic(b'base2-media-decoder:arbitrary\n'))
