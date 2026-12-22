import subprocess
from unittest import TestCase
from unittest.mock import patch

from api.services import media_inspector_webm as webm


class SavedWebMTimeline(TestCase):
    def trial(self, status, receipt, ticks=(0, 1)):
        def execute(*args, **kwargs):
            kwargs['stdout'].write(receipt)
            self.assertEqual(kwargs['input'], b'saved bytes')
            self.assertEqual(args[0], (webm.HELPER,))
            self.assertLessEqual(kwargs['timeout'], 6)
            self.assertEqual(kwargs['env'], {'LC_ALL': 'C'})
            return subprocess.CompletedProcess(args, status)
        clock = iter(ticks)
        with patch.object(subprocess, 'run', side_effect=execute):
            return webm.saved_webm_timeline(b'saved bytes', deadline=8, clock=lambda: next(clock))

    def test_receipt_carries_checked_timeline_and_frame_count(self):
        self.assertEqual(self.trial(0, b'code=0 ns=600000000 frames=6\n'), (600000000, 6))

    def test_helper_does_not_admit_incomplete_or_unqualified_input(self):
        for code, result in ((11, 'structure_incomplete'), (16, 'structure_incomplete'),
                             (24, 'timeline_unqualified'), (25, 'timeline_unqualified'),
                             (26, 'timeline_budget'), (-9, 'timeline_helper')):
            with self.subTest(code=code), self.assertRaisesRegex(webm.WebMTimelineError, result):
                self.trial(code, b'code=0 ns=600000000 frames=6\n')

    def test_invalid_output_cannot_be_taken_as_a_native_pass(self):
        samples = (b'', b'code=0 ns=0 frames=6\n', b'code=0 ns=28800000000001 frames=6\n',
                   b'code=0 ns=600000000 frames=1\n', b'code=0 ns=600000000 frames=10001\n',
                   b'code=0 ns=600000000 frames=6\ntrailing log', b'x' * 81)
        for sample in samples:
            with self.subTest(sample=sample), self.assertRaisesRegex(webm.WebMTimelineError, 'receipt_invalid'):
                self.trial(0, sample)

    def test_end_to_end_deadline_and_byte_budget_still_apply(self):
        with self.assertRaisesRegex(webm.WebMTimelineError, 'timeline_budget'):
            self.trial(0, b'code=0 ns=600000000 frames=6\n', ticks=(0, 9))
        with patch.object(subprocess, 'run') as execute, self.assertRaisesRegex(webm.WebMTimelineError, 'timeline_budget'):
            webm.saved_webm_timeline(b'x' * (webm.CAP_BYTES + 1), deadline=20, clock=lambda: 0)
        execute.assert_not_called()


    def test_above_old_boundary_uses_same_pipe_and_deadline(self):
        # Wrapper-only control; this is not encoded media or native proof.
        content = b"x" * (2 * 1024**2 + 1)

        def execute(*args, **kwargs):
            self.assertIs(kwargs["input"], content)
            self.assertNotIn("stdin", kwargs)
            self.assertEqual(kwargs["timeout"], 3)
            kwargs["stdout"].write(b"code=0 ns=600000000 frames=6\n")
            return subprocess.CompletedProcess(args, 0)

        with patch.object(subprocess, "run", side_effect=execute):
            self.assertEqual(webm.saved_webm_timeline(content, deadline=3, clock=lambda: 0),
                             (600000000, 6))

    def test_empty_native_output_retains_only_exit_and_receipt_size(self):
        for exit_code, typed in ((0, "receipt_invalid"), (-25, "timeline_helper")):
            with self.subTest(exit_code=exit_code), self.assertRaisesRegex(webm.WebMTimelineError, typed) as err:
                self.trial(exit_code, b"")
            self.assertEqual(err.exception.helper_exit, exit_code)
            self.assertEqual(err.exception.receipt_bytes, 0)


class SavedVP8OpusAgreement(TestCase):
    def _observation(self, width=640, height=360, duration=None, streams=2):
        from api.services.media_inspector_mediainfo import Observation
        return Observation('video/webm', duration, width, height, streams)

    def test_pair_helper_uses_explicit_mode_and_exact_same_input(self):
        payload = b'opaque saved bytes'
        def native(argv, **options):
            self.assertEqual(argv, (webm.HELPER, '--saved-vp8-opus'))
            self.assertIs(options['input'], payload)
            self.assertLessEqual(options['timeout'], 6)
            options['stdout'].write(b'code=0 ns=2508000000 frames=25 audio=126 w=640 h=360\n')
            return subprocess.CompletedProcess(argv, 0)
        clock = iter([0, 1])
        with patch.object(subprocess, 'run', side_effect=native):
            self.assertEqual(webm._saved_pair_native(payload, deadline=7, clock=lambda:next(clock)),
                             (2508000000,25,126,640,360))

    def test_mux_and_playback_are_separate_measures(self):
        import time
        data = b'opaque saved bytes'
        now = time.monotonic()
        a = (2508000000,25,126,640,360,2500000000)
        b = (2509000000,25,126,640,360)
        with patch.object(webm,'_saved_pair_measure',return_value=a) as first, patch.object(
                webm,'_saved_pair_native',return_value=b) as second:
            self.assertEqual(webm.corroborate_saved_vp8_opus(
                data,self._observation(),lambda:self._observation(duration=2500),deadline=now+5
            ),2509000000)  # exact 1ms is permitted; use conservative mux end, not playback.
            first.assert_called_once_with(data,deadline=now+5)
            second.assert_called_once_with(data,deadline=now+5)

    def test_pair_mismatches_fail_closed(self):
        import time
        a = (2508000000,25,126,640,360,2500000000)
        for b,full in (
            ((2509000001,25,126,640,360),self._observation(duration=2500)),
            ((2508000000,25,125,640,360),self._observation(duration=2500)),
            ((2508000000,25,126,641,360),self._observation(duration=2500)),
            ((2508000000,25,126,640,360),self._observation(duration=2508)),
            ((2508000000,25,126,640,360),self._observation(duration=2500,streams=3)),
            ((2508000000,25,126,640,360),self._observation(duration=2500,width=641)),
        ):
            with patch.object(webm,'_saved_pair_measure',return_value=a), patch.object(
                    webm,'_saved_pair_native',return_value=b), self.assertRaisesRegex(
                    webm.WebMTimelineError,'timeline_disagreement'):
                webm.corroborate_saved_vp8_opus(b'same bytes',self._observation(),
                                               lambda full=full: full,deadline=time.monotonic()+5)

    def test_no_single_parser_or_clipped_receipt_can_supply_positive(self):
        import time
        with patch.object(webm,'_saved_pair_measure',side_effect=webm.ReviewError('terminal_missing')), patch.object(
                webm,'_saved_pair_native',side_effect=AssertionError('unqualified input reached native')), self.assertRaisesRegex(
                webm.WebMTimelineError,'structure_incomplete'):
            webm.corroborate_saved_vp8_opus(b'clipped',self._observation(),lambda:None,deadline=time.monotonic()+5)
