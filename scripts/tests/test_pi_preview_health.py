"""Synthetic wire fixtures only. Never run the health or status SSH transport."""
import hashlib
import json
import unittest
from contextlib import redirect_stderr
from io import StringIO
from unittest.mock import patch

from scripts.python import pi_preview, pi_preview_health as h


class HealthTests(unittest.TestCase):
    def setUp(self):
        self.args = dict(project_id='example',profile_id='testing',preview_id='preview-one',
                         expected_revision='1'*40,policy_revision='2'*64)
        self.req = h.build_request(enabled=True, **self.args)
        digest = hashlib.sha256(json.dumps(self.req,sort_keys=True,separators=(',',':')).encode()).hexdigest()
        self.reply = dict(self.req,status='ok',error_code='HEALTH_EVIDENCE_READ',
                          protocol_revision='project-preview-health-v1',request_digest=digest,
                          outcome='healthy',reason='CHECKS_PASSED',observed_revision='1'*40,
                          observed_at=1000,expires_at=1300,evaluated_at=1050,evidence_digest='3'*64,
                          producer='sample-producer',execution_authority=False,provider_calls=0,vault_reads=0)

    def parse(self, now=1051, **changes):
        return h.parse_response(self.req,0,json.dumps(self.reply | changes).encode(),now=now)

    def test_disabled_and_unregistered(self):
        with self.assertRaisesRegex(h.HealthError,'HEALTH_DISABLED'):
            h.build_request(**self.args)
        with redirect_stderr(StringIO()), patch('subprocess.Popen') as popen, self.assertRaises(SystemExit):
            try:
                pi_preview.main(['health'])
            finally:
                popen.assert_not_called()

    def test_requests(self):
        self.assertNotEqual(self.req['request_id'],h.build_request(enabled=True,**self.args)['request_id'])
        for key,value in [('project_id','https://invalid.test'),('profile_id','aa'),('preview_id','test\n'),
                          ('expected_revision','A'*40),('policy_revision','0'*63)]:
            with self.subTest(key=key),self.assertRaisesRegex(h.HealthError,'INVALID_REQUEST'):
                h.build_request(enabled=True,**(self.args | {key:value}))

    def test_fresh_outcomes(self):
        cases = [('healthy','CHECKS_PASSED','1'*40),('absent','VERIFIED_ABSENT',None),
                 ('unhealthy','CHECK_FAILED','1'*40),('unhealthy','REVISION_MISMATCH','4'*40),
                 ('unhealthy','ARTIFACT_MISMATCH','1'*40),
                 *(('unknown',r,None) for r in ('PROBE_UNAVAILABLE','PROBE_TIMEOUT','INTEGRITY_FAILURE'))]
        for outcome,reason,rev in cases:
            with self.subTest(reason=reason):
                self.assertEqual(self.parse(outcome=outcome,reason=reason,observed_revision=rev),
                                 h.HealthResult(outcome,reason))

    def test_clock_boundaries(self):
        self.assertEqual(self.parse(now=1300).outcome,'stale')
        self.assertEqual(self.parse(now=1049).reason,'CLOCK_UNCERTAIN')
        self.assertEqual(self.parse(now=1301,evaluated_at=1300,outcome='stale',reason='EVIDENCE_EXPIRED').outcome,'stale')
        self.assertEqual(self.parse(now=1001,evaluated_at=999,outcome='unknown',reason='CLOCK_UNCERTAIN').outcome,'unknown')
        for change in [dict(expires_at=1301),dict(expires_at=1000),dict(evaluated_at=999),
                       dict(evaluated_at=1300),dict(evaluated_at=True),dict(observed_at=1.0)]:
            with self.assertRaises(h.HealthError):
                self.parse(**change)

    def test_missing_receipt(self):
        fields = dict(observed_revision=None, observed_at=None, expires_at=None, producer=None,
                      evidence_digest=None,outcome='unknown')
        for reason in ('EVIDENCE_MISSING','EVIDENCE_UNAVAILABLE_OR_INVALID'):
            self.assertEqual(self.parse(**fields,reason=reason).reason,reason)
        with self.assertRaises(h.HealthError):
            self.parse(**(fields | dict(producer='unexpected')),reason='EVIDENCE_MISSING')

    def test_exact_echo_digest_types_and_metadata(self):
        for key in self.req.keys() | {'request_digest','error_code','protocol_revision','status'}:
            with self.subTest(key=key),self.assertRaises(h.HealthError):
                self.parse(**{key:'changed'})
        for change in [dict(schema_version=3.0),dict(extra=0),dict(execution_authority=0),
                       dict(provider_calls=False),dict(vault_reads=1),dict(producer='../x'),
                       dict(reason='PROBE_TIMEOUT'),dict(reason=['CHECKS_PASSED']),dict(observed_revision='5'*40),
                       dict(outcome='absent',reason='VERIFIED_ABSENT'),dict(evidence_digest='x'*64)]:
            with self.assertRaises(h.HealthError):
                self.parse(**change)

    def test_failures_have_no_outcome(self):
        refusal=dict(schema_version=1,status='refused',execution_authority=False,provider_calls=0,vault_reads=0)
        for code in ('PROJECT_DENIED','PROFILE_UNREGISTERED','SOURCE_OR_POLICY_DRIFT','CALLER_REVOKED'):
            raw=json.dumps(refusal | dict(error_code=code)).encode()
            with self.assertRaisesRegex(h.HealthError,'HEALTH_REFUSED'):
                h.parse_response(self.req,2,raw)
            with self.assertRaisesRegex(h.HealthError,'INVALID_RESPONSE'):
                h.parse_response(self.req,0,raw)
        for rc,raw,code in [(255,b'PRIVATE_CANARY','TRANSPORT_FAILED'),(None,b'','TIMEOUT'),
                           (2,json.dumps(self.reply).encode(),'INVALID_RESPONSE'),
                           (0,b'{"status":1,"status":2}','INVALID_RESPONSE'),(0,b' '*65537,'INVALID_RESPONSE'),
                           (0,b'\xff','INVALID_RESPONSE'),(0,b'{','INVALID_RESPONSE')]:
            with self.assertRaisesRegex(h.HealthError,code) as err:
                h.parse_response(self.req,rc,raw)
            self.assertNotIn('PRIVATE_CANARY',str(err.exception))

    def test_fresh_read_never_falls_back_to_prior_success(self):
        self.assertEqual(self.parse().outcome,'healthy')
        fresh = h.build_request(enabled=True, **self.args)
        previous = json.dumps(self.reply).encode()
        with self.assertRaises(h.HealthError):
            h.parse_response(fresh,0,previous,now=1052)
        # Pending, superseded, event-gap and expired authority share this public shape.
        public_unknown = self.reply | fresh | dict(
            request_digest=hashlib.sha256(h.canonical(fresh)).hexdigest(),
            outcome='unknown',reason='EVIDENCE_UNAVAILABLE_OR_INVALID',observed_at=None,
            expires_at=None,evidence_digest=None,observed_revision=None,producer=None)
        self.assertEqual(h.parse_response(fresh,0,json.dumps(public_unknown).encode(),now=1052),
                         h.HealthResult('unknown','EVIDENCE_UNAVAILABLE_OR_INVALID'))
        for code,data in [(0,dict(public_unknown,watermark=5)),(0,dict(public_unknown,outcome='healthy')),
                          (255,{}),(None,{})]:
            with self.assertRaises(h.HealthError):
                h.parse_response(fresh,code,json.dumps(data).encode(),now=1052)
