"""Check durable negative evidence without fabricating a native HTTP pass."""
from pathlib import Path
import hashlib
from email.message import Message
import io
import json
from urllib.error import HTTPError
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


    def test_exact_rate_limit_replays_same_put_once_after_server_window(self):
        proof = Proof('http://127.0.0.1:18080', None, None, None, [])
        proof.stage = 'negative-quarantine'
        error = self.http_error(429, 'media_rate_limit_exceeded', '29')
        reply = self.http_error(200, 'unused', '')
        with patch.object(proof.opener, 'open', side_effect=[error, reply]) as op, \
             patch.object(proof, 'evidence') as evidence, \
             patch.object(proof.http.__globals__['time'], 'sleep') as sleep:
            proof.http('PUT', '/media/v1/assets/test/content', 200, payload=b'fixture',
                       headers={'Upload-Grant': 'test-grant'})
            sleep.assert_called_once_with(29.25)
            self.assertIs(op.call_args_list[0].args[0], op.call_args_list[1].args[0])
            self.assertEqual(op.call_args_list[1].args[0].data, b'fixture')
            self.assertEqual(evidence.call_args_list[0].kwargs['outcome'], 'waiting-for-rate-limit')

    def test_no_retry_for_untrusted_delay_other_error_or_wrong_stage(self):
        proof = Proof('http://127.0.0.1:18080', None, None, None, [])
        for code, detail, header, stage, method in [
            (429, 'media_rate_limit_exceeded', '61', 'negative-quarantine', 'PUT'),
            (429, 'media_rate_limit_exceeded', 'bad', 'negative-quarantine', 'PUT'),
            (429, 'media_rate_limit_exceeded', '1', 'positive-quarantine', 'PUT'),
            (429, 'media_rate_limit_exceeded', '1', 'negative-quarantine', 'POST'),
            (429, 'media_upload_capacity_exhausted', '1', 'negative-quarantine', 'PUT'),
            (503, 'media_rate_limit_unavailable', '1', 'negative-quarantine', 'PUT'),
        ]:
            with self.subTest(code=code, detail=detail, header=header, stage=stage, method=method):
                proof.stage = stage
                error = self.http_error(code, detail, header)
                with patch.object(proof.opener, 'open', side_effect=[error]) as op, \
                     patch.object(proof, 'evidence'), patch.object(proof.http.__globals__['time'], 'sleep') as sleep, \
                     patch('sys.stderr', new_callable=io.StringIO):
                    with self.assertRaisesRegex(Failure, 'http-status'):
                        proof.http(method, '/media/v1/assets/test/content', 200, payload=b'fixture')
                    op.assert_called_once()
                    sleep.assert_not_called()

    def test_second_rate_limit_is_a_failure_not_an_unbounded_retry(self):
        proof = Proof('http://127.0.0.1:18080', None, None, None, [])
        proof.stage = 'negative-quarantine'
        errors = [self.http_error(429, 'media_rate_limit_exceeded', '1') for _ in range(2)]
        with patch.object(proof.opener, 'open', side_effect=errors) as op, \
             patch.object(proof, 'evidence'), patch.object(proof.http.__globals__['time'], 'sleep') as sleep, \
             patch('sys.stderr', new_callable=io.StringIO) as stderr:
            with self.assertRaisesRegex(Failure, 'http-status'):
                proof.http('PUT', '/media/v1/assets/test/content', 200, payload=b'fixture')
            self.assertEqual(op.call_count, 2)
            sleep.assert_called_once_with(1.25)
            self.assertIn('status=429 error=media_rate_limit_exceeded', stderr.getvalue())

    def test_safe_preview_uses_same_asset_and_verifies_response_bytes(self):
        proof = Proof('http://127.0.0.1:18080', None, None, None, [])
        # Minimal internal shape for an HTTP proof unit; not a real PNG/native pass.
        blob = b'\x89PNG\r\n\x1a\n' + bytes(4) + b'IHDR' + (640).to_bytes(4, 'big') + (160).to_bytes(4, 'big')
        digest = hashlib.sha256(blob).hexdigest()
        variant = dict(name='safe', mediaType='image/png', inlineSafe=True, sha256=digest,
                       byteSize=len(blob), width=640, height=160)
        detail = dict(id=ASSET, status='ready', sha256=SHA, variants=[variant])
        grant = 'synthetic-secret-do-not-log-' * 2
        content = dict(id=ASSET, status='ready', sha256=SHA, downloadGrant=grant)
        with patch.object(proof, 'http', side_effect=[content, (blob, 'image/png', digest)]) as http, \
             patch.object(proof, 'evidence') as evidence:
            proof.verify_safe_preview(ASSET, SHA, detail)
            self.assertEqual(http.call_args_list[0].args, ('GET', '/content/v1/assets/' + ASSET, 200))
            self.assertEqual(http.call_args_list[1].args, ('GET', '/media/v1/assets/' + ASSET + '/content', 200))
            self.assertEqual(http.call_args_list[1].kwargs['headers']['Download-Grant'], grant)
            self.assertTrue(http.call_args_list[1].kwargs['binary'])
            self.assertNotIn(grant, repr(evidence.call_args))
            self.assertEqual(evidence.call_args.kwargs['outcome'], 'safe-preview-verified')
        for reply in ((blob, 'audio/ogg', digest), (blob, 'image/png', SHA),
                      (blob[:-1]+b'x', 'image/png', digest)):
            with self.subTest(reply=reply[1:]), patch.object(proof, 'http', side_effect=[content, reply]), \
                 self.assertRaisesRegex(Failure, 'safe-preview-byte-binding'):
                proof.verify_safe_preview(ASSET, SHA, detail)
        with patch.object(proof, 'http', return_value=dict(content, id='other')) as http, \
             self.assertRaisesRegex(Failure, 'safe-preview-grant'):
            proof.verify_safe_preview(ASSET, SHA, detail)
        http.assert_called_once()

    def test_binary_http_returns_only_bounded_content_type_and_digest(self):
        proof = Proof('http://127.0.0.1:18080', None, None, None, [])
        headers = Message()
        headers['Content-Type'] = 'image/png'
        headers['X-Content-SHA256'] = SHA
        payload = b'test binary'
        reply = HTTPError('http://127.0.0.1:18080', 200, 'fixture', headers, io.BytesIO(payload))
        with patch.object(proof.opener, 'open', return_value=reply), patch.object(proof, 'evidence'):
            self.assertEqual(proof.http('GET', '/preview', 200, binary=True), (payload, 'image/png', SHA))
        oversized = HTTPError('http://127.0.0.1:18080', 200, 'fixture', headers, io.BytesIO(bytes(65537)))
        with patch.object(proof.opener, 'open', return_value=oversized), patch.object(proof, 'evidence'), \
             self.assertRaisesRegex(Failure, 'http-reply-limit'):
            proof.http('GET', '/preview', 200, binary=True)

    @staticmethod
    def http_error(code, detail, delay):
        headers = Message()
        headers['Retry-After'] = delay
        return HTTPError('http://127.0.0.1:18080', code, 'fixture', headers,
                         io.BytesIO(json.dumps({'detail': detail}).encode()))


if __name__ == '__main__':
    main()
