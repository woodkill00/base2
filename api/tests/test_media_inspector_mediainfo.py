import unittest

from api.services.media_inspector_mediainfo import MediaInfoError, Observation, Step, _bounded_fields, observe


class MediaInfoObservationTests(unittest.TestCase):
    def test_valid_video_is_an_observation_only(self):
        info = _bounded_fields('MPEG-4', '400', '32', '24', (1, 0, 0, 0, 0, 0))
        self.assertEqual((info.media_type, info.duration_milliseconds, info.width, info.height),
                         ('video/mp4', 400, 32, 24))
        self.assertFalse(hasattr(info, 'duration_evidence'))

    def test_valid_audio_does_not_require_dimensions_or_duration(self):
        info = _bounded_fields('Ogg', '', '', '', (0, 1, 0, 0, 0, 0))
        self.assertEqual((info.media_type, info.duration_milliseconds, info.stream_count),
                         ('audio/ogg', None, 1))

    def test_fail_closed_on_limits_and_unknown_shapes(self):
        for fields in (
            ('MPEG-4', 'NaN', '32', '24', (1, 0, 0, 0, 0, 0)),
            ('MPEG-4', '28800001', '32', '24', (1, 0, 0, 0, 0, 0)),
            ('MPEG-4', '400', '32', '', (1, 0, 0, 0, 0, 0)),
            ('MPEG-4', '400', '4096', '4096', (1, 0, 0, 0, 0, 0)),
            ('MPEG-4', '400', '32', '24', (8, 9, 0, 0, 0, 0)),
            ('MPEG-4', '400', '', '', (0, 1, 0, 0, 0, 0)),
            ('Ogg', '400', '32', '24', (1, 0, 0, 0, 0, 0)),
            ('other', '400', '', '', (0, 1, 0, 0, 0, 0)),
        ):
            with self.subTest(fields=fields), self.assertRaises(MediaInfoError):
                _bounded_fields(*fields)



class DriverBoundaryTests(unittest.TestCase):
    def test_success_closes_native_handle(self):
        spy = _Spy([Step(True, None)])
        self.assertEqual(observe(b'ab', 'video/mp4', driver_factory=lambda: spy).duration_milliseconds, 400)
        self.assertTrue(spy.closed)

    def test_repeat_seek_is_rejected_and_handle_closed(self):
        spy = _Spy([Step(False, 1), Step(False, 1)])
        with self.assertRaisesRegex(MediaInfoError, 'mediainfo_seek'):
            observe(b'ab', 'video/mp4', driver_factory=lambda: spy)
        self.assertTrue(spy.closed)

    def test_rejects_mismatched_mime_and_closes_handle(self):
        spy = _Spy([Step(True, None)])
        with self.assertRaisesRegex(MediaInfoError, 'mediainfo_type_mismatch'):
            observe(b'ab', 'video/webm', driver_factory=lambda: spy)
        self.assertTrue(spy.closed)


class _Spy:
    def __init__(self, steps):
        self.steps = iter(steps)
        self.closed = False

    def start(self, total, offset):
        pass

    def feed(self, data):
        return next(self.steps)

    def finish(self):
        return Observation('video/mp4', 400, 32, 24, 1)

    def close(self):
        self.closed = True
