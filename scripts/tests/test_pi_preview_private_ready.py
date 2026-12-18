"""Private readiness projection over local synthetic inputs only."""
import hashlib
import json
import unittest

from api.startup import evaluate_readiness
from scripts.python.pi_preview_release import readiness_response
from scripts.python.pi_preview_status import canonical


class PrivateReady(unittest.TestCase):
    def setUp(self):
        self.manifest = dict(schema_version=1,kind='base2-oci-release-v1',revision='a'*40,
                             components=dict(api='b'*64,frontend='c'*64))
        self.pin = hashlib.sha256(canonical(self.manifest)).hexdigest()

    def response(self, role, probe, index_digest=None):
        raw = readiness_response(role,self.manifest,registered_revision='a'*40,
                                 registered_digest=self.pin,probe=probe,index_digest=index_digest)
        header, body = raw.split(b'\r\n\r\n')
        self.assertEqual(header.count(b'Content-Length:'),1)
        self.assertIn(b'Content-Length: %d'%len(body),header)
        self.assertNotIn(b'Content-Encoding',header)
        status = int(header.split()[1])
        self.assertIn(status,(200,503))
        self.assertEqual(json.loads(body),dict(ready=status==200,revision='a'*40,artifact_digest=self.pin))
        return status

    def test_index_digest(self):
        pin = hashlib.sha256(b'index').hexdigest()
        self.assertEqual(self.response('frontend',lambda:b'index',pin),200)
        self.assertEqual(self.response('frontend',lambda:b'changed',pin),503)

    def test_api_consistency(self):
        status,payload = evaluate_readiness(probes=dict(database=lambda:False,schema=lambda:True,
            redis=lambda:True,celery=lambda:True),celery_required=True,startup_components={})
        self.assertEqual(self.response('api',lambda:(status,payload)),503)
        with self.assertRaisesRegex(ValueError,'inconsistent'):
            self.response('api',lambda:(200,dict(payload,ok=True)))
        del payload['checks']['database']
        with self.assertRaisesRegex(ValueError,'invalid local checks'):
            self.response('api',lambda:(status,payload))

    def test_wrong_release(self):
        self.pin = '0'*64
        with self.assertRaisesRegex(ValueError,'binding'):
            self.response('frontend',lambda:b'index',hashlib.sha256(b'index').hexdigest())
