import runpy
import subprocess
import unittest
from unittest.mock import patch

s=runpy.run_path("seal-review.py")
cmd=s["command"]; error=s["ReviewRejected"]


class Diagnostics(unittest.TestCase):
    def test_http_status_retains_actual_exit_without_stderr(self):
        result=subprocess.CompletedProcess(["gh"], 17, b"raw body",b"gh: Request rejected (HTTP 403) URL?sig=private")
        with patch.object(subprocess,"run",return_value=result):
            with self.assertRaisesRegex(error,r"evidence-job-log-download: exit=17 category=http-403") as seen:
                cmd("evidence-job-log-download", ["gh"], timeout=25)
        self.assertNotIn("private",str(seen.exception))

    def test_root_write_failure_is_not_ambiguous(self):
        result=subprocess.CompletedProcess(["sudo"], 1, b"",b"mkdir: cannot create directory hidden: File exists")
        with patch.object(subprocess,"run",return_value=result):
            with self.assertRaisesRegex(error,r"root-receipt-write: exit=1 category=filesystem-path-conflict"):
                cmd("root-receipt-write", ["sudo"], timeout=8)

    def test_timeout_and_oversized_response_fail_closed(self):
        with patch.object(subprocess,"run",side_effect=subprocess.TimeoutExpired(["gh"],25,stderr=b"secret")):
            with self.assertRaisesRegex(error,"evidence-job-log-download: timed-out"):
                cmd("evidence-job-log-download", ["gh"], timeout=25)
        with patch.object(subprocess,"run",return_value=subprocess.CompletedProcess(["gh"],0,b"abc",b"")):
            with self.assertRaisesRegex(error,"review-run-fetch: response-too-large"):
                cmd("review-run-fetch",["gh"],timeout=20,max_size=2)

    def test_success_keeps_exact_bytes(self):
        with patch.object(subprocess,"run",return_value=subprocess.CompletedProcess(["gh"],0,b"evidence",b"")):
            self.assertEqual(cmd("evidence-job-log-download",["gh"],timeout=25),b"evidence")

    def test_log_prefix_normalization_keeps_duplicate_timestamps(self):
        entry=b"2026-12-16T09:00:00.0000000Z runnerImage=exact kernel=exact"
        row=b"browser\tstep\t"+entry+b"\n"
        raw=row+row+b"browser\tunknown\tGitHub CLI informational line\n"
        normal=s["normalize_sanitized_job_log"](raw, "browser")
        self.assertEqual(normal,entry+b"\n"+entry+b"\n")

    def test_log_for_wrong_or_unbound_job_refused(self):
        with self.assertRaisesRegex(error,"unexpected-job-prefix"):
            s["normalize_sanitized_job_log"](b"other\tstep\t2026-12-16T09:00:00Z sample\n","browser")
        with self.assertRaisesRegex(error,"no-timestamped-entries"):
            s["normalize_sanitized_job_log"](b"browser\tunknown\tno timestamps\n","browser")
