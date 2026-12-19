import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

REPO = "woodkill00/base2"
ROOT = Path(__file__).resolve().parents[2]
RUN = "actions/runs/71"
JOBS = RUN + "/attempts/1/jobs?per_page=100"
ARTIFACTS = RUN + "/artifacts?per_page=100"
EVENT = {"repository":{"full_name":REPO},"workflow_run":{
    "id":71,"run_attempt":1,"event":"pull_request","status":"completed","conclusion":"failure",
    "path":".github/workflows/ci-frontend.yml","head_sha":"a"*40}}
GH = """#!/usr/bin/env python3
import json,os,sys
from pathlib import Path
root=Path(os.environ["OBSERVER_FIXTURE_DIR"])
prefix="repos/woodkill00/base2/"
assert sys.argv[1]=="api" and sys.argv[-1].startswith(prefix)
key=sys.argv[-1][len(prefix):]
with (root/"calls").open("a") as f: print(key,file=f)
out=json.loads((root/"api.json").read_text())[key]
if out is None:
    print("not-a-private-token-should-never-be-printed",file=sys.stderr)
    sys.exit(1)
print(json.dumps(out))
"""


class Observer(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.d = Path(self.tmp.name)
        gh = self.d/"gh"
        gh.write_text(GH); gh.chmod(0o700)
        (self.d/"event.json").write_text(json.dumps(EVENT))
        self.env = {**os.environ,"PATH":str(self.d)+os.pathsep+os.environ["PATH"],
                    "OBSERVER_FIXTURE_DIR":str(self.d)}
        self.api = {RUN:copy.deepcopy(EVENT["workflow_run"]),
                    JOBS:{"jobs":[{"id":345,"status":"completed","conclusion":"failure",
                                  "steps":[{"name":"Retain job evidence receipt","number":1,
                                            "status":"completed","conclusion":"success"}]}]},
                    ARTIFACTS:{"artifacts":[{"id":991,"name":"ci-evidence-job-71-1-frontend-0","expired":True},
                                                  {"id":992,"name":"ci-evidence-job-71-2-frontend-0","expired":False}]}}

    def run_module(self,module,*args):
        return subprocess.run([sys.executable,"-m",module,*map(str,args)],
                              cwd=ROOT,env=self.env,capture_output=True,text=True,timeout=15)

    def observer(self, *args):
        (self.d/"api.json").write_text(json.dumps(self.api))
        r=self.run_module("scripts.python.ci_observer","--repo",REPO,"--event",self.d/"event.json",
                          "--output",self.d/"index.json","--artifact-dir",self.d/"diagnostics", *args)
        self.assertNotIn("not-a-private-token",r.stdout+r.stderr)
        return r

    def load(self,path):
        return json.loads((self.d/path).read_text())

    def calls(self):
        return (self.d/"calls").read_text().splitlines()

    def test_both_reports_identical_and_fetches_drop_from_five_to_three(self):
        (self.d/"api.json").write_text(json.dumps(self.api))
        for r in (self.run_module("scripts.python.pr_ci_diagnostics","--repo",REPO,"--event",self.d/"event.json",
                                  "--artifact-dir",self.d/"legacy"),
                  self.run_module("scripts.python.ci_evidence","--repo",REPO,"--run",71,"--attempt",1,
                                  "--output",self.d/"legacy.json")):
            self.assertEqual(r.returncode,0,r.stderr)
        self.assertEqual(sorted(self.calls()),sorted([RUN,JOBS,JOBS,ARTIFACTS,ARTIFACTS]))
        (self.d/"calls").unlink()
        r=self.observer()
        self.assertEqual(r.returncode,0,r.stderr)
        self.assertCountEqual(self.calls(),[RUN,JOBS,ARTIFACTS])
        for lhs,rhs in [("index.json","legacy.json"),("diagnostics/summary.md","legacy/summary.md"),
                        ("diagnostics/diagnostics.json","legacy/diagnostics.json")]:
            self.assertEqual((self.d/lhs).read_bytes(),(self.d/rhs).read_bytes())
        self.assertEqual([a["state"] for a in self.load("index.json")["artifacts"]],["expired","origin-unverified"])

    def test_trusted_advisory_exact_match_without_report_or_fetch_changes(self):
        run = "actions/runs/50404913578"
        jobs = run + "/attempts/1/jobs?per_page=100"
        artifacts = run + "/artifacts?per_page=100"
        event = copy.deepcopy(EVENT)
        event["workflow_run"].update(id=50404913578,
                                     head_sha="79dfe99248697c00bb0bb63db31102e12768a2c6",
                                     # Attempt and profile are never sourced from arbitrary event fields.
                                     profile="DO-NOT-PUBLISH-EVENT-DETAILS",
                                     trusted_catalog_ref="a"*40)
        (self.d/"event.json").write_text(json.dumps(event))
        self.api = {
            run: copy.deepcopy(event["workflow_run"]),
            jobs: {"jobs": [{"id":155516488808, "status":"completed", "conclusion":"failure",
                              "steps":[{"name":"DO-NOT-PUBLISH-STEP-DETAILS","number":1,
                                        "status":"completed","conclusion":"failure"}]}]},
            artifacts: {"artifacts":[]},
        }
        ref = subprocess.check_output(["git","rev-parse","HEAD"],cwd=ROOT,text=True).strip()
        workflow = (ROOT/".github/workflows/pr-ci-diagnostics.yml").read_text()
        self.assertIn("ref: ${{ github.sha }}",workflow)
        self.assertIn("TRUSTED_CATALOG_REF: ${{ github.sha }}",workflow)
        self.assertIn('--trusted-catalog-ref "$TRUSTED_CATALOG_REF"',workflow)
        baseline = self.observer()
        self.assertEqual(baseline.returncode,0,baseline.stderr)
        files = ("index.json","diagnostics/summary.md","diagnostics/diagnostics.json")
        before = [(self.d/name).read_bytes() for name in files]
        (self.d/"calls").unlink()
        observed = self.observer("--trusted-catalog-ref",ref)
        self.assertEqual(observed.returncode,baseline.returncode)
        self.assertIn("recorded provider-neutral policy failure",observed.stdout)
        self.assertNotIn("DO-NOT-PUBLISH",observed.stdout+observed.stderr)
        self.assertEqual([(self.d/name).read_bytes() for name in files],before)
        self.assertCountEqual(self.calls(),[run,jobs,artifacts])

        wrong = self.observer("--trusted-catalog-ref","a"*40)
        self.assertIn("advisory: unknown",wrong.stdout)
        self.api[run]["run_attempt"] = 2
        earlier = self.observer("--trusted-catalog-ref",ref)
        self.assertIn("advisory: unknown",earlier.stdout)
        self.api[run]["run_attempt"] = 1
        self.api[jobs] = None
        denied = self.observer("--trusted-catalog-ref",ref)
        self.assertIn("advisory: unknown",denied.stdout)

        self.api[run]["head_sha"] = "b"*40
        conflict = self.observer("--trusted-catalog-ref",ref)
        self.assertEqual(conflict.returncode,2)
        self.assertIn("advisory: unknown",conflict.stdout)

    def test_denied_jobs_and_artifacts_fetched_once_and_remain_unavailable(self):
        self.api[JOBS]=self.api[ARTIFACTS]=None
        r=self.observer()
        self.assertEqual(r.returncode,0,r.stderr)
        self.assertCountEqual(self.calls(),[RUN,JOBS,ARTIFACTS])
        index=self.load("index.json"); raw=self.load("diagnostics/diagnostics.json")
        self.assertEqual((index["jobsState"],index["artifactState"]),("unavailable","unavailable"))
        self.assertTrue(raw["workflows"]["CI (frontend)"]["evidence_incomplete"])

    def test_historical_event_never_uses_latest_jobs_or_receipt_as_current(self):
        self.api[RUN]["run_attempt"]=2
        r=self.observer()
        self.assertEqual(r.returncode,0,r.stderr)
        self.assertCountEqual(self.calls(),[RUN,JOBS,ARTIFACTS])
        out=self.load("index.json")
        self.assertEqual((out["runAttempt"],out["sourceState"]),(1,"historical-attempt"))
        self.assertIsNone(out["artifacts"][1]["declaredAttempt"])

    def test_wrong_head_or_attempt_roll_back_fails_before_jobs_or_artifact(self):
        for name,value in [("head_sha","b"*40),("run_attempt",0)]:
            with self.subTest(name=name):
                self.api[RUN]=copy.deepcopy(EVENT["workflow_run"]);self.api[RUN][name]=value
                (self.d/"calls").unlink(missing_ok=True)
                self.assertEqual(self.observer().returncode,2)
                self.assertEqual(self.calls(),[RUN])
                self.assertEqual(self.load("index.json")["status"],"unavailable")
                self.assertFalse((self.d/"diagnostics/diagnostics.json").exists())


if __name__ == "__main__":
    unittest.main()
