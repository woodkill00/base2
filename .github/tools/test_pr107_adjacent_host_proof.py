import hashlib
import importlib.util
import json
from pathlib import Path
import unittest
spec=importlib.util.spec_from_file_location('proof',Path(__file__).with_name('adjacent-host-proof.py'))
proof=importlib.util.module_from_spec(spec)
spec.loader.exec_module(proof)
def pre():
    return dict(environment=dict(lang='en',dir='ltr',fontSize='16px',forced=False,light=True,motion=False,layout=None),
                runtime=dict(browserVersion='26.0',platform='linux',architecture='x64',kernel='7.0.0-1018-aws',
                         node='v24.20.0',runnerImage='ubuntu24',runnerVersion='20261129.29.1',fontsHash='a'*64))
def record(inner):
    return b'sequence-environment-evidence '+json.dumps(dict(schemaVersion=1,
        environmentHash=hashlib.sha256(inner.encode()).hexdigest(),serializedPreimage=inner)).encode()
class TargetHostProof(unittest.TestCase):
    def test_exact_preimage_survives_export_without_raw_log(self):
        inner=json.dumps(pre(),separators=(',',':'))
        result=proof.rows(b'private: confidential\n'+record(inner),'webkit','7.0.0-1018-aws')
        self.assertEqual([x['serializedPreimage'] for x in result],[inner])
        self.assertNotIn('confidential',str(result))
    def test_wrong_kernel_and_unknown_fields_refused(self):
        x=pre()
        self.assertEqual(proof.rows(record(json.dumps(x)),'webkit','7.0.0-1020-azure'),[])
        x['private']='not for export'
        self.assertEqual(proof.rows(record(json.dumps(x)),'webkit','7.0.0-1018-aws'),[])
    def test_duplicate_field_and_missing_marker_refused(self):
        dup=json.dumps(pre()).replace('"lang": "en"','"lang": "not-approved", "lang": "en"')
        self.assertEqual(proof.rows(record(dup),'webkit','7.0.0-1018-aws'),[])
        self.assertEqual(proof.rows(b'missing','webkit','7.0.0-1018-aws'),[])
