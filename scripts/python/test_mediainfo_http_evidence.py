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
                        jobError='media_decoder_failed', jobState='failed', jobSource=SHA)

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
                       dict(decision='accepted'), dict(jobSource='b' * 64), dict(source='b' * 64)):
            with self.subTest(change=change), self.assertRaises(Failure):
                Proof.negative_terminal(dict(self.row, **change), 'failed', SHA)

    def test_failure_summary_does_not_export_uncontrolled_db_values(self):
        self.assertEqual(Proof.durable_trace(dict(state='secret', jobState='secret', jobError='secret')),
                         dict(state='unknown', assetFound=True, jobState='unknown', workerError='unclassified'))


if __name__ == '__main__':
    main()
