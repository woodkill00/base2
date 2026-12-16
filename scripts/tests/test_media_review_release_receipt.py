from copy import deepcopy
from hashlib import sha256
import json
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.python import media_review_release_receipt as receipt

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


    def make_seal(self, index):
        bundle = deepcopy(self.bundle)
        bundle["source"]["runId"] = str(20 + index)
        raw = json.dumps(bundle)
        auth = dict(self.authority, approvalRunId=40 + index, approvalHeadSha=f"{index:040x}",
                    evidenceRunId=20 + index, bundleSha256=sha256(raw.encode()).hexdigest())
        return dict(authorization=auth, bundleText=raw)

    def envelope(self):
        return {"schemaVersion": 2, "activeProfile": "aws",
                "reviews": [{"profile": "aws", "seal": self.make_seal(1)},
                            {"profile": "azure", "seal": self.make_seal(2)}]}

    @patch.object(receipt, "reviewed_files")
    def test_legacy_and_two_independent_seals(self, verify):
        verify.return_value = {receipt.FIXTURE, "only-legacy"}
        self.assertEqual(receipt.reviewed_profile_files(Path("."), self.seal), verify.return_value)
        verify.assert_called_once_with(Path("."), self.seal)
        verify.reset_mock()
        data = self.envelope()
        verify.side_effect = [{receipt.FIXTURE, "only-aws"}, {receipt.FIXTURE, "only-azure"}]
        self.assertEqual(receipt.reviewed_profile_files(Path("."), data),
                         {receipt.FIXTURE, "only-aws", "only-azure"})
        self.assertEqual([call.args[1] for call in verify.call_args_list],
                         [entry["seal"] for entry in data["reviews"]])

    @patch.object(receipt, "reviewed_files")
    def test_duplicate_or_missing_profile_and_invalid_schema_rejected(self, verify):
        for mutate in (lambda data: data.update(activeProfile="different"),
                       lambda data: data.update(schemaVersion=True),
                       lambda data: data.update(reviews=data["reviews"][:1]),
                       lambda data: data["reviews"][1].update(profile="aws"),
                       lambda data: data["reviews"][1].update(profile="../path"),
                       lambda data: data["reviews"][1].update(injected=True)):
            data = self.envelope()
            mutate(data)
            with self.assertRaises(ValueError):
                receipt.reviewed_profile_files(Path("."), data)
        verify.assert_not_called()

    @patch.object(receipt, "reviewed_files", return_value={receipt.FIXTURE, "same"})
    def test_collision_duplicate_evidence_other_source_or_invalid_seal(self, verify):
        data = self.envelope()
        with self.assertRaisesRegex(ValueError, "path-collision"):
            receipt.reviewed_profile_files(Path("."), data)
        verify.return_value = {receipt.FIXTURE, "first"}
        data["reviews"][1]["seal"] = data["reviews"][0]["seal"]
        with self.assertRaisesRegex(ValueError, "duplicate-profile-evidence"):
            receipt.reviewed_profile_files(Path("."), data)
        data = self.envelope()
        second = data["reviews"][1]["seal"]
        bundle = json.loads(second["bundleText"])
        bundle["source"]["sourceTree"] = "e" * 40
        raw = json.dumps(bundle)
        second["bundleText"] = raw
        second["authorization"].update(candidateTree="e" * 40, bundleSha256=sha256(raw.encode()).hexdigest())
        with self.assertRaisesRegex(ValueError, "cross-profile-source"):
            receipt.reviewed_profile_files(Path("."), data)
        data = self.envelope()
        data["reviews"][1]["seal"]["bundleText"] += " "
        with self.assertRaisesRegex(ValueError, "authority-mismatch"):
            receipt.reviewed_profile_files(Path("."), data)

    def test_json_duplicate_key_rejected(self):
        with self.assertRaisesRegex(ValueError, "duplicate-key"):
            json.loads('{"x":{"y":1,"y":2}}', object_pairs_hook=receipt.strict_pairs)


if __name__ == "__main__":
    unittest.main()
