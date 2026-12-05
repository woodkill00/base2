from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from scripts.python.compose_start_evidence import LIMIT, receipt, tail
from scripts.python.release_process_evidence import identity


class ComposeStartupTests(unittest.TestCase):
    def event(self, stage='start', attempt=1, code=1, raw=b''):
        return receipt(identity('a'*40,'b'*40,90,3),stage,attempt,code,
                       '2026-12-04T12:00:00Z','2026-12-04T12:00:05Z',raw)

    def test_first_failure_independently_retained_from_cleanup_and_success(self):
        history=[self.event(raw=b'GET registry returned 429 Too Many Requests; SYNTHETIC_PRIVATE_MARKER'),
                 self.event('retry-cleanup',code=0),self.event(attempt=2,code=0)]
        self.assertEqual([r['category'] for r in history],['registry-quota','completed','completed'])
        self.assertEqual([r['exitCode'] for r in history],[1,0,0])
        self.assertEqual([r['composeAttempt'] for r in history],[1,1,2])
        self.assertNotIn('SYNTHETIC_PRIVATE_MARKER',json.dumps(history))
        self.assertTrue(all(r['run']==90 and r['attempt']==3 for r in history))

    def test_unknown_errors_are_not_public_and_never_a_pass(self):
        row=self.event(raw=b'arbitrary fixture private data')
        self.assertEqual((row['category'],row['outcome']),('unclassified','failure'))
        self.assertNotIn('private data',json.dumps(row))

    def test_tail_and_specific_stable_failures(self):
        raw=tail(BytesIO(b'x'*(LIMIT*3)+b'\n504 Gateway Timeout'))
        self.assertEqual(len(raw),LIMIT)
        self.assertEqual(self.event(raw=raw)['category'],'upstream-timeout')
        self.assertEqual(self.event(raw=b'pull access denied')['category'],'image-unavailable')

    def test_final_cleanup_without_observed_start_has_no_attempt_number(self):
        row = self.event('final-cleanup', attempt=0, code=0)
        self.assertIsNone(row['composeAttempt'])
        self.assertEqual(row['outcome'], 'success')

    def test_invalid_attempt_and_exit_rejected(self):
        with self.assertRaises(ValueError): self.event(attempt=0)
        with self.assertRaises(ValueError): self.event(code=256)

    def test_smoke_workflow_keeps_retry_exit_and_captures_first_attempt(self):
        root = Path(__file__).resolve().parents[2]
        for name in ('ci-smoke.yml',):
            workflow = (root / '.github/workflows' / name).read_text()
            def script(step):
                body = workflow.split(f'      - name: {step}\n', 1)[1].split('\n      - name:', 1)[0]
                return '\n'.join(line[10:] for line in body.split('        run: |\n', 1)[1].splitlines())
            initial = script('Start stack (docker compose)')
            terminal = script('Stop stack')
            for scenario in ('retry', 'hard-fail', 'evidence-unavailable'):
                with self.subTest(workflow=name, scenario=scenario), tempfile.TemporaryDirectory() as folder:
                    temp = Path(folder)
                    mock = temp / 'docker'
                    mock.write_text("""#!/usr/bin/env bash
if [[ "$*" == *" down "* ]]; then exit "${FAKE_CLEANUP_STATUS:-0}"; fi
if [[ "$*" != *" up "* ]]; then exit 91; fi
if [[ "$FAKE_SCENARIO" == hard-fail ]]; then
  echo 'SYNTHETIC_PRIVATE_MARKER'; exit 63
fi
if [[ ! -f "$RUNNER_TEMP/started" ]]; then
  touch "$RUNNER_TEMP/started"
  echo '429 Too Many Requests toomanyrequests SYNTHETIC_PRIVATE_MARKER'; exit 1
fi
exit 0
""")
                    mock.chmod(0o755)
                    sleep = temp / 'sleep'
                    sleep.write_text('#!/usr/bin/env bash\nexit 0\n')
                    sleep.chmod(0o755)
                    if scenario == 'evidence-unavailable':
                        py = temp / 'python3'
                        py.write_text('#!/usr/bin/env bash\nexit 42\n')
                        py.chmod(0o755)
                    env = dict(os.environ, GITHUB_RUN_ID='90', GITHUB_RUN_ATTEMPT='3',
                               RUNNER_TEMP=folder, FAKE_SCENARIO=scenario,
                               PATH=folder + ':' + os.environ['PATH'])
                    first = subprocess.run(['bash', '-c', initial], cwd=root, env=env,
                                           capture_output=True, text=True, timeout=15)
                    end = subprocess.run(['bash', '-c', terminal], cwd=root,
                                         env={**env, 'FAKE_CLEANUP_STATUS':'17'},
                                         capture_output=True, text=True, timeout=15)
                    self.assertEqual(first.returncode, 63 if scenario == 'hard-fail' else 0, first.stderr)
                    self.assertEqual(end.returncode, 17, end.stderr)
                    self.assertNotIn('SYNTHETIC_PRIVATE_MARKER', first.stdout + first.stderr)
                    receipts = temp / 'base2-compose-stages.jsonl'
                    if scenario == 'evidence-unavailable':
                        self.assertFalse(receipts.exists())
                        self.assertIn('provider outcome is unchanged', first.stderr)
                        continue
                    rows = [json.loads(line) for line in receipts.read_text().splitlines()]
                    self.assertEqual([r['operation'] for r in rows], ['start', 'final-cleanup'] if
                                     scenario == 'hard-fail' else ['start','retry-cleanup','start','final-cleanup'])
                    self.assertEqual([r['exitCode'] for r in rows], [63,17] if
                                     scenario == 'hard-fail' else [1,0,0,17])
                    self.assertEqual(rows[0]['category'], 'unclassified' if
                                     scenario == 'hard-fail' else 'registry-quota')
