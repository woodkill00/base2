import io
import json
from pathlib import Path
import os
import subprocess
import tempfile
import unittest

from progress import Progress, lines

HERE = Path(__file__).resolve().parent
HEAD = "ab" * 20


class ProgressTest(unittest.TestCase):
    def setUp(self):
        self.progress = Progress("build", 42, HEAD, 1, clock=lambda: 0)

    def feed(self, *events):
        for event in events:
            self.progress.event(event)
        return {r["stage"]: r for r in self.progress.receipt()["stages"]}

    def test_layer_identity_status_and_configure(self):
        stages = self.feed(
            b"#4 [builder 13/80] RUN wget $RAV1E_URL secret-token",
            b"#4 DONE 12.8s",
            b"#5 [builder 14/80] RUN configure something unclassified",
            b"#5 CACHED",
            b"#6 [builder 15/80] RUN ./configure --toolchain=hardened",
            b"#6 22.6 BASE2_FFMPEG_CONFIGURE_OK",
            b"#6 ERROR: failure includes sensitive output",
            b"#7 [parity-export 1/1] COPY --from=builder confidential paths",
            b"#7 CANCELED",
        )
        self.assertEqual(stages["buildkit-4"]["components"], ["rav1e"])
        self.assertEqual(stages["buildkit-5"]["position"], 14)
        self.assertEqual(
            [stages["buildkit-" + str(n)]["status"] for n in range(4, 8)],
            ["completed", "cached", "failed", "canceled"],
        )
        self.assertEqual(stages["ffmpeg-configure"]["status"], "completed")
        for forbidden in ("secret-token", "sensitive output", "confidential paths"):
            self.assertNotIn(forbidden, json.dumps(stages))

    def test_reject_command_output_and_unbounded_or_partial_lines(self):
        stages = self.feed(
            b"#5 0.01 [builder 2/9] RUN nested command",
            b"#5 0.02 ERROR: nested output is not a BuildKit status",
            b"#6 [rejected 2/9] RUN unknown target",
            b"#7 [builder 25/9] RUN implausible ordinal",
            b"BASE2_PROGRESS arbitrary-token started",
            b"BASE2_PROGRESS srt-loopback completed",
        )
        self.assertEqual(stages, {})
        data = b"x" * 80000 + b"#12 DONE 2.1s\n#3 DONE 0.1s\n#2 DONE"
        self.assertEqual(list(lines(io.BytesIO(data))), [b"#3 DONE 0.1s"])

    def test_stage_count_capped(self):
        for n in range(1, 300):
            self.progress.event(f"#{n} [builder 2/99] RUN make".encode())
        self.assertEqual(len(self.progress.receipt()["stages"]), 256)
        self.assertTrue(self.progress.receipt()["truncated"])

    def exercise(self, mode, code, program, *, timeout=False):
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch)
            evidence = root / "evidence"
            evidence.mkdir()
            env = dict(os.environ, RUNNER_TEMP=scratch, GITHUB_SHA=HEAD,
                       GITHUB_RUN_ID="42", GITHUB_RUN_ATTEMPT="1",
                       GITHUB_STEP_SUMMARY=str(root / "summary"))
            command = ["timeout", "0.35s"] if timeout else []
            result = subprocess.run(
                ["bash", str(HERE / "observed.sh"), mode, str(evidence), "--",
                 *command, "bash", "-c", program], env=env,
                capture_output=True, timeout=8)
            self.assertEqual(result.returncode, code, result.stderr)
            self.assertNotIn(b"secret-credential", result.stdout + result.stderr)
            self.assertFalse(list(root.glob("base2-ffmpeg-console.*")))
            receipt = json.loads((evidence / (mode + "-progress.json")).read_text())
            outcome = json.loads((evidence / (mode + "-outcome.json")).read_text())
            self.assertEqual(outcome["exitCode"], code)
            self.assertEqual(receipt["sourceCommit"], HEAD)
            return receipt["stages"], outcome["status"], result.stdout

    def test_observed_build_timeout_preserves_active_and_completed_stages(self):
        stages, status, stdout = self.exercise("build", 124,
            """printf '%s\n' 'BASE2_PROGRESS container-build started' \
              '#44 [builder 20/51] RUN wget $RAV1E_URL secret-credential' \
              '#44 DONE 2.7s' '#45 [builder 21/51] RUN make secret-credential'
            sleep 3""", timeout=True)
        self.assertEqual(status, "timed_out")
        self.assertEqual([stage["status"] for stage in stages], ["started", "completed", "started"])
        self.assertEqual(stages[-1]["position"], 21)
        self.assertIn(b"base2Stage", stdout)

    def test_observed_runtime_failure_does_not_claim_completion(self):
        stages, status, _ = self.exercise("runtime", 7,
            """printf '%s\n' 'BASE2_PROGRESS https-loopback started' 'secret-credential'; exit 7""")
        self.assertEqual(status, "failed")
        self.assertEqual([(r["stage"], r["status"]) for r in stages], [("https-loopback", "started")])

    def test_observed_runtime_pass(self):
        stages, status, _ = self.exercise("runtime", 0,
            """printf '%s\n' 'BASE2_PROGRESS srt-loopback started' 'BASE2_PROGRESS srt-loopback completed'""")
        self.assertEqual(status, "passed")
        self.assertEqual(stages[-1]["status"], "completed")


class DiagnosticExitTests(unittest.TestCase):
    def exercise(self, child, trace, progress, projection):
        import sys
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            evidence = root / 'evidence'
            evidence.mkdir()
            # Inert readers consume the pipe to avoid replacing the child exit with SIGPIPE.
            reader = root / 'python3'
            reader.write_text("""#!/bin/bash
case "$1" in
  */progress.py) cat >/dev/null; exit "$PROGRESS" ;;
  */project_build_log.py) if (( PROJECTION )); then exit "$PROJECTION"; fi ;;
esac
exec "$REAL_PYTHON" "$@"
""")
            trace_reader = root / 'tee'
            trace_reader.write_text("""#!/bin/bash
if [[ "$1" == -a ]]; then exec /usr/bin/tee "$@"; fi
/usr/bin/tee "$@"
exit "$TRACE"
""")
            for tool in (reader, trace_reader):
                tool.chmod(0o700)
            env = dict(os.environ, PATH=str(root) + os.pathsep + os.environ['PATH'],
                       REAL_PYTHON=sys.executable, PROGRESS=str(progress), TRACE=str(trace),
                       PROJECTION=str(projection), RUNNER_TEMP=directory, GITHUB_SHA=HEAD,
                       GITHUB_RUN_ID='42', GITHUB_RUN_ATTEMPT='2', GITHUB_STEP_SUMMARY=str(root/'summary'))
            result = subprocess.run(['bash', str(HERE/'observed.sh'), 'build', str(evidence),
                                     '--', 'bash', '-c', 'echo PRIVATE >&2; exit "$1"', 'fixture', str(child)],
                                    env=env, capture_output=True, timeout=8)
            outcome = json.loads((evidence/'build-outcome.json').read_text())
            failure = json.loads((evidence/'compile-failure.json').read_text())
            self.assertEqual(outcome['childExitCode'], child)
            self.assertEqual(outcome['traceExitCode'], trace)
            self.assertEqual(outcome['projectorExitCode'], progress)
            self.assertEqual(outcome['failureProjectorExitCode'], projection)
            self.assertEqual(outcome['wrapperExitCode'], result.returncode)
            self.assertEqual(outcome['exitCode'], result.returncode)
            self.assertEqual(result.returncode, 2 if trace or progress else child)
            if projection:
                self.assertEqual(failure, {'status': 'diagnostic_projection_failed'})
            else:
                self.assertEqual(failure['exitCode'], child)
                self.assertEqual(failure['attempt'], 2)
            self.assertFalse(list(root.glob('base2-ffmpeg-console.*')))
            self.assertNotIn(b'PRIVATE', result.stdout + result.stderr)
            self.assertNotIn('PRIVATE', (root/'summary').read_text())
            return outcome['status']

    def test_simultaneous_failure(self):
        self.assertEqual(self.exercise(17, 6, 9, 5), 'diagnostics_failed')

    def test_timeout_with_failed_progress(self):
        self.assertEqual(self.exercise(124, 0, 9, 0), 'diagnostics_failed')

    def test_trace_failure_blocks_success(self):
        self.assertEqual(self.exercise(0, 6, 0, 0), 'diagnostics_failed')

    def test_projection_failure_preserves_kill(self):
        self.assertEqual(self.exercise(137, 0, 0, 3), 'killed')


if __name__ == "__main__":
    unittest.main()
