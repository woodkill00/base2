from copy import deepcopy
from hashlib import sha256
import json
import unittest

from scripts.python.media_review_release_receipt import review_identity, protected_receipt

class MediaReceiptTests(unittest.TestCase):
    def setUp(self):
        self.identity=dict(sourceCommit="a"*40,sourceTree="b"*40,runId="65",attempt="1")
        self.bundle=dict(kind="unsigned-media-review-bundle",approvalRequired=True,source=self.identity)
        self.raw=json.dumps(self.bundle)
        self.authority=dict(purpose="media-reference-metadata-only",reviewerId=43331523,
                            approvalEnvironmentId=30904031875,approvalAttempt=1,approvalRunId=85,
                            approvalHeadSha="c"*40,bundleSha256=sha256(self.raw.encode()).hexdigest(),
                            candidateCommit="a"*40,candidateTree="b"*40,evidenceRunId=65,evidenceAttempt=1)
        self.seal=dict(authorization=self.authority,bundleText=self.raw)

    def test_identity_bound(self):
        self.assertEqual(review_identity(self.seal),(self.identity,self.bundle))

    def test_owner_run_environment_and_digest_are_required(self):
        bad_fields=dict(purpose="something-else",reviewerId=5,approvalEnvironmentId=6,
                        approvalAttempt=2,approvalRunId=0,approvalHeadSha="HEAD",bundleSha256="0"*64)
        for key,value in bad_fields.items():
            with self.subTest(key=key), self.assertRaisesRegex(ValueError,"authority"):
                review_identity(dict(self.seal,authorization=dict(self.authority,**{key:value})))

    def test_rejects_different_candidate_tree_or_run(self):
        for key,value in dict(candidateTree="c"*40,evidenceRunId=98,evidenceAttempt=2).items():
            with self.subTest(key=key), self.assertRaisesRegex(ValueError,"source-or-scope"):
                review_identity(dict(self.seal,authorization=dict(self.authority,**{key:value})))

    def test_tampered_bundle_is_rejected(self):
        with self.assertRaisesRegex(ValueError,"authority"):
            review_identity(dict(self.seal,bundleText=self.raw+" "))

if __name__ == "__main__":
    unittest.main()
