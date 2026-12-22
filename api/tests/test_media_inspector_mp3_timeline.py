from fractions import Fraction
from pathlib import Path
import unittest

from api.services.media_inspector_mp3_timeline import Mp3TimelineError, bounded_layer3_milliseconds


ROOT = Path(__file__).resolve().parents[1] / 'experiments/mediainfo/fixtures/audio-admission'


class Mp3TimelineTests(unittest.TestCase):
    def test_known_complete_files_produce_an_upper_bound(self):
        for filename in ('cbr-info.mp3', 'vbr-xing-tag.mp3'):
            with self.subTest(filename=filename):
                content = (ROOT / filename).read_bytes()
                result = bounded_layer3_milliseconds(content)
                self.assertIsInstance(result, Fraction)
                self.assertGreaterEqual(result, 700)
                with self.assertRaisesRegex(Mp3TimelineError, 'mp3_duration_limit'):
                    bounded_layer3_milliseconds(content, maximum_ms=699)

    def test_incomplete_fixture_and_suffix_are_not_treated_as_duration(self):
        valid = (ROOT / 'cbr-info.mp3').read_bytes()
        for data in ((ROOT / 'truncated-mp3-fixture.mp3').read_bytes(), valid + b'x', valid[:-1]):
            with self.subTest(length=len(data)), self.assertRaises(Mp3TimelineError):
                bounded_layer3_milliseconds(data)

    def test_tag_only_does_not_pass(self):
        for data in (b'ID3\x04\x00\x00\x00\x00\x00\x00', b'TAG' + bytes(125)):
            with self.assertRaises(Mp3TimelineError):
                bounded_layer3_milliseconds(data)
