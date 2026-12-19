"""Replay the existing sanitized index through the optional closeout entrypoint."""

import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from scripts.python.ci_evidence import collect, registry


ROOT = Path(__file__).resolve().parents[2]
HEAD = "a"*40
RUN = {"id":71,"run_attempt":2,"head_sha":HEAD,"event":"pull_request","conclusion":"failure"}
RULES = registry()[".github/workflows/ci-smoke.yml"]


def raw_index():
    jobs = [
        {"id":901,"conclusion":"failure","steps":[
            {"number":1,"name":"private-log-sentinel","conclusion":"failure"},
            {"number":2,"name":"Upload compose logs on failure","conclusion":"failure"},
            {"number":3,"name":"Stop stack","conclusion":"cancelled"},
        ]},
        {"id":902,"conclusion":"failure","steps":[
            {"number":7,"name":"private-log-sentinel","conclusion":"timed_out"},
        ]},
        {"id":903,"conclusion":"skipped","steps":[]},
    ]
    artifacts = [
        {"id":999,"name":"ci-evidence-job-71-1-smoke-0","expired":False},
        {"id":998,"name":"ci-evidence-job-71-2-smoke-0","expired":True},
    ]
    return collect("woodkill00/base2",RUN,2,RULES,jobs,artifacts)


class Closeout(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.path = Path(d.name)/"index.json"

    def run_tool(self,index,*extra,expected=0,head=HEAD,attempt=2):
        raw = json.dumps(index).encode("utf-8")
        self.path.write_bytes(raw)
        r = subprocess.run([sys.executable,"-m","scripts.python.ci_closeout",str(self.path),
                            "--head",head,"--run","71","--attempt",str(attempt),*extra],
                           cwd=ROOT,capture_output=True,text=True,timeout=5)
        self.assertEqual(r.returncode,expected,r.stdout+r.stderr)
        self.assertEqual(self.path.read_bytes(),raw)
        self.assertNotIn("private-log-sentinel",r.stdout+r.stderr)
        return json.loads(r.stdout)

    def test_separate_first_stage_retention_and_independent_sibling(self):
        out = self.run_tool(raw_index(),"--expected-job","901","--expected-job","902","--expected-job","903",
                            "--expected-job","904")
        self.assertEqual(out["independentFailureJobs"],[901,902])
        self.assertEqual(out["missingJobIds"],[904])
        self.assertEqual(out["jobInventory"],"observed-missing")
        first,second,skipped = out["jobs"]
        self.assertEqual((first["firstFailedStage"]["step"],second["firstFailedStage"]["step"]),(1,7))
        self.assertEqual(first["failedStages"][1]["relation"],"later-retention-or-cleanup-failure")
        self.assertEqual(first["causalDiagnosis"],"requires-source-evidence")
        self.assertEqual(first["cleanupStages"][0]["state"],"cancelled")
        self.assertEqual(first["cleanupVerification"],"not-established")
        self.assertEqual(skipped["state"],"skipped")
        self.assertFalse(out["requiredVerdictVerified"])
        self.assertFalse(out["repairExecuted"])
        self.assertEqual([a["state"] for a in out["artifacts"]],["expired","origin-unverified"])
        self.assertTrue(all(not a["contentsVerified"] for a in out["artifacts"]))

    def test_missing_visibility_is_unknown_not_zero_or_pass(self):
        index = collect("woodkill00/base2",RUN,2,RULES,None,None)
        out = self.run_tool(index,"--expected-job","901")
        self.assertEqual(out["jobInventory"],"unavailable")
        self.assertIsNone(out["missingJobIds"])
        self.assertEqual(out["artifactInventory"],"unavailable")
        self.assertEqual(out["nextAction"],"verify-job-inventory-and-retained-proof")
        self.assertFalse(out["requiredVerdictVerified"])
        out = self.run_tool(raw_index())
        self.assertEqual(out["jobInventory"],"unknown-expectations")
        self.assertIsNone(out["missingJobIds"])

    def test_wrong_revision_attempt_and_duplicate_absent_evidence_refused(self):
        idx = raw_index()
        self.assertEqual(self.run_tool(idx,expected=2,head="b"*40)["status"],"incomplete")
        self.assertEqual(self.run_tool(idx,expected=2,attempt=1)["status"],"incomplete")
        self.assertEqual(self.run_tool({"status":"unavailable"},expected=2)["status"],"incomplete")
        bad = copy.deepcopy(idx)
        bad["jobs"].append(copy.deepcopy(bad["jobs"][0]))
        self.assertEqual(self.run_tool(bad,expected=2)["status"],"incomplete")

    def test_foreign_artifact_claim_and_false_stage_names_cannot_be_promoted(self):
        idx = raw_index()
        idx["artifacts"][0].update(state="retained",declaredAttempt=1)
        idx["jobs"][0]["steps"][0]["name"]="private-log-sentinel"
        out = self.run_tool(idx)
        a = next(x for x in out["artifacts"] if x["artifactId"]==idx["artifacts"][0]["id"])
        self.assertEqual(a["state"],"origin-unverified")
        self.assertFalse(a["contentsVerified"])
        self.assertNotIn("stage",out["jobs"][0]["firstFailedStage"])

    def test_retention_failure_alone_is_first_observed_not_product_root_cause(self):
        idx = raw_index()
        idx["jobs"][0]["steps"].pop(0)
        row = self.run_tool(idx)["jobs"][0]
        self.assertEqual(row["firstFailedStage"]["role"],"retention")
        self.assertEqual(row["causalDiagnosis"],"requires-source-evidence")


if __name__ == "__main__":
    unittest.main()
