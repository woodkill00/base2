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
