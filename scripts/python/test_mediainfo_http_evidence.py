"""Check durable negative evidence without fabricating a native HTTP pass."""
from pathlib import Path
import runpy
from unittest import TestCase, main
from unittest.mock import patch
import subprocess

mod = runpy.run_path(str(Path(__file__).resolve().parents[2] / 'e2e' / 'support' / 'mediainfo_http.py'))
Proof, Failure = mod['Proof'], mod['Failure']
SHA = 'a' * 64
ASSET = '00000000-0000-0000-0000-000000000000'


class DurableEvidence(TestCase):
    def setUp(self):
        self.row = dict(state='failed', source=SHA, version=1, objectSha=None,
                        materializedVersion=False, decision=None, safeVariant=False,
                        jobError='media_decoder_failed', jobState='failed', jobSource=SHA,
                        jobAttempt=3, jobMaxAttempts=3)

    def test_query_keeps_unmaterialized_assets_and_binds_job_version(self):
        with patch.object(subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, '', '')) as run:
            self.assertEqual(Proof(None, None, None, None, []).persisted(ASSET), {})
        query = run.call_args.kwargs['input']
        self.assertIn('LEFT JOIN sitecontent_mediaobjectversion', query)
        self.assertIn("j.idempotency_key='inspect:' || a.id::text || ':' || a.current_object_version::text", query)
        self.assertIn('START TRANSACTION READ ONLY', query)

    def test_exact_failed_job_without_accepted_output(self):
        self.assertTrue(Proof.negative_terminal(self.row, 'failed', SHA))

    def test_retryable_or_missing_result_is_not_proof(self):
        self.assertFalse(Proof.negative_terminal({}, 'unknown', SHA))
        self.assertFalse(Proof.negative_terminal(dict(self.row, jobState='retryable'), 'quarantined', SHA))
        self.assertFalse(Proof.negative_terminal(dict(self.row, jobError='media_inspector_timeout'), 'failed', SHA))

    def test_promoted_output_or_bad_digest_cannot_pass(self):
        for change in (dict(safeVariant=True), dict(materializedVersion=True),
                       dict(decision='accepted'), dict(jobSource='b' * 64), dict(source='b' * 64), dict(jobAttempt=2)):
            with self.subTest(change=change), self.assertRaises(Failure):
                Proof.negative_terminal(dict(self.row, **change), 'failed', SHA)

    def test_failure_summary_does_not_export_uncontrolled_db_values(self):
        self.assertEqual(Proof.durable_trace(dict(state='secret', jobState='secret', jobError='secret')),
                         dict(state='unknown', assetFound=True, jobState='unknown', workerError='unclassified',
                              jobAttempt=None, jobMaxAttempts=None))

    def test_live_observer_waits_for_known_worker_retries_but_requires_terminal(self):
        proof = Proof(None, None, None, None, [])
        clock = proof.observe.__globals__['time']
        for known in (True, False):
            with self.subTest(known=known):
                ticks = [0.0]
                pending = dict(self.row, state='quarantined', jobState='running', jobAttempt=1,
                               jobError='media_decoder_failed' if known else 'media_inspector_timeout')
                records = []
                def poll(_):
                    return self.row if ticks[0] >= 160 else pending
                def sleep(seconds):
                    ticks[0] += seconds
                with patch.object(clock, 'monotonic', side_effect=lambda: ticks[0]), \
                     patch.object(clock, 'sleep', side_effect=sleep), \
                     patch.object(proof, 'persisted', side_effect=poll), \
                     patch.object(proof, 'evidence', side_effect=lambda stage, **entry: records.append(entry)):
                    if known:
                        proof.observe('negative', ASSET, SHA)
                        self.assertEqual(records[-1]['outcome'], 'not-promoted')
                        self.assertEqual(records[-1]['jobAttempt'], 3)
                        self.assertEqual(sum(r['outcome'] == 'waiting-for-configured-retries' for r in records), 1)
                    else:
                        with self.assertRaisesRegex(Failure, 'durable-result-timeout'):
                            proof.observe('negative', ASSET, SHA)
                        self.assertLess(ticks[0], 160)


if __name__ == '__main__':
    main()
