from copy import deepcopy
import hashlib
import json
import unittest

from media_review_authority import authorize, ReviewRejected, REPO, REPO_ID, OWNER_ID, ENV_NAME, ENV_ID, REVIEW_WORKFLOW, REVIEW_BRANCH, PURPOSE


class AuthorityTest(unittest.TestCase):
    def setUp(self):
        self.bundle = b'{"synthetic":true}'
        self.candidate = dict(candidateCommit="a"*40, candidateTree="b"*40,
                              evidenceRunId=1_200, evidenceAttempt=1)
        self.request = dict(self.candidate, purpose=PURPOSE,
                            bundleSha256=hashlib.sha256(self.bundle).hexdigest())
        self.head = "c"*40
        self.run = dict(id=1400, run_attempt=1, workflow_id=1500, path=REVIEW_WORKFLOW,
                        head_sha=self.head, head_branch=REVIEW_BRANCH, event="push",
                        status="completed", conclusion="success",
                        repository=dict(full_name=REPO,id=REPO_ID),
                        head_repository=dict(full_name=REPO,id=REPO_ID))
        self.decisions = [dict(environments=[dict(name=ENV_NAME,id=ENV_ID)],
                               state="approved",user=dict(id=OWNER_ID,type="User"))]

    def call(self, **changes):
        request = changes.pop("request_bytes", json.dumps(self.request).encode())
        blob = hashlib.sha1(b"blob "+str(len(request)).encode()+b"\0"+request,
                            usedforsecurity=False).hexdigest()
        inputs = dict(bundle=self.bundle, expected_candidate=self.candidate, request_bytes=request,
                      request_git_blob=blob,run=self.run,decisions=self.decisions,
                      source_commit=dict(sha="a"*40,tree=dict(sha="b"*40)),
                      expected_run_id=1400,expected_review_head=self.head,expected_workflow_id=1500)
        inputs.update(changes)
        return authorize(**inputs)

    def test_authority_and_bundle(self):
        p=self.call()
        self.assertEqual(p["approvalRunId"], 1400)
        self.assertEqual(p["bundleSha256"], self.request["bundleSha256"])
        self.assertNotIn("nativeVerdict", p)

    def test_wrong_run_or_repo(self):
        variants = dict(id=1,run_attempt=2,workflow_id=999,path=".github/workflows/other.yml",
                        head_sha="d"*40,head_branch="main",event="pull_request",
                        status="in_progress",conclusion="failure",
                        head_repository=dict(full_name="another/fork",id=99))
        for key,value in variants.items():
            with self.subTest(key=key), self.assertRaises(ReviewRejected):
                self.call(run=dict(self.run, **{key:value}))

    def test_wrong_candidate_or_evidence(self):
        for key,value in (("candidateTree","f"*40),("evidenceRunId",99),("evidenceAttempt",2)):
            with self.subTest(key=key), self.assertRaises(ReviewRejected):
                self.call(expected_candidate=dict(self.candidate, **{key:value}))
        with self.assertRaisesRegex(ReviewRejected,"candidate-commit-tree"):
            self.call(source_commit=dict(sha="a"*40,tree=dict(sha="e"*40)))

    def test_wrong_owner_environment_or_state(self):
        for changes in (dict(user=dict(id=42,type="User")),dict(user=dict(id=OWNER_ID,type="Bot")),
                        dict(state="rejected"),dict(environments=[dict(name=ENV_NAME,id=42)])):
            decision=deepcopy(self.decisions[0])
            decision.update(changes)
            with self.subTest(changes=changes), self.assertRaises(ReviewRejected):
                self.call(decisions=[decision])
        for choices in ([],self.decisions*2):
            with self.assertRaisesRegex(ReviewRejected,"ambiguous-approval"):
                self.call(decisions=choices)

    def test_bundle_and_git_blob_are_both_bound(self):
        with self.assertRaisesRegex(ReviewRejected,"unreviewed-bundle"):
            self.call(bundle=b'{"different":true}')
        with self.assertRaisesRegex(ReviewRejected,"blob-mismatch"):
            self.call(request_git_blob="d"*40)
        with self.assertRaisesRegex(ReviewRejected,"duplicate"):
            self.call(request_bytes=b'{"purpose":"A","purpose":"B"}')


if __name__ == "__main__":
    unittest.main()
