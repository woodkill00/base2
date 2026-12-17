import unittest
from copy import deepcopy
from visual_runner_coverage import coverage

def record(kernel, job):
    return {"worker":{"kernel":kernel,"os":"ubuntu","osVersion":"24.04","architecture":"x86_64",
                      "image":"20261129.29.1"},
            "authorization":{"candidateCommit":"1"*40,"candidateTree":"2"*40,
             "approvalRunId":7,"approvalWorkflowId":8,"approvalHeadSha":"3"*40,"bundleSha256":"4"*64,
             "evidenceRunId":9,"evidenceAttempt":1,"evidenceJobId":job,"evidenceHeadSha":"5"*40}}

class RunnerCoverage(unittest.TestCase):
    def test_profiles(self):
        azure=record("7.0.0-1020-azure",41)
        aws=record("7.0.0-1018-aws",42)
        old=deepcopy(aws)
        old["authorization"]["candidateTree"]="8"*40
        reused=deepcopy(azure); reused["worker"]["kernel"]=aws["worker"]["kernel"]
        unknown=deepcopy(aws); unknown["worker"]["image"]="other-image"
        for rows,reason in [
            ([azure,aws],None),([azure],"missing-current-aws"),([aws],"missing-current-azure"),
            ([azure,old],"different-reviewed-source"),([azure,reused],"runner-evidence-reused"),
            ([azure,azure],"unexpected-or-duplicate-profile"),([azure,unknown],"unqualified-runner-profile"),
        ]:
            with self.subTest(reason=reason):
                self.assertEqual(coverage({"schemaVersion":1,"profiles":rows}),reason)
