"""Exercise advisory catalog selection and ancestry using the actual CLI."""

import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
CATALOG = Path("scripts/config/ci-known-incidents.json")
KNOWN = json.loads((ROOT / CATALOG).read_text())


class KnownIncidents(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)
        self.repo = self.dir / "repo"
        self.repo.mkdir()
        self.observation = self.dir / "evidence.json"
        self.env = {**os.environ, "HOME":d.name, "GIT_CONFIG_NOSYSTEM":"1",
                    "GIT_TERMINAL_PROMPT":"0", "LC_ALL":"C"}
        self.git("init", "-q")
        self.git("config","user.name","Synthetic fixture")
        self.git("config","user.email","fixture@example.invalid")
        self.git("commit","--allow-empty","-qm","pre-fix candidate")
        self.old = self.git("rev-parse","HEAD")
        guard = self.repo / KNOWN["incidents"][0]["regression"]
        guard.parent.mkdir(parents=True)
        guard.write_text("# synthetic guard")
        self.git("add",str(guard.relative_to(self.repo)))
        self.git("commit","-qm","fixture fix")
        self.fix = self.git("rev-parse","HEAD")
        data = copy.deepcopy(KNOWN)
        data["incidents"][0]["fixCommit"] = self.fix
        fixture_path = self.repo/CATALOG
        fixture_path.parent.mkdir(parents=True)
        fixture_path.write_text(json.dumps(data))
        self.git("add",str(CATALOG))
        self.git("commit","-qm","fixture trusted catalog")
        self.trusted = self.git("rev-parse","HEAD")

    def git(self,*args):
        return subprocess.check_output(["git","-C",str(self.repo),*args],env=self.env,text=True).strip()

    def check(self, observed, candidate=None, catalog_ref=None, rc=0):
        self.observation.write_text(json.dumps(observed))
        result = subprocess.run(
            [sys.executable,"-m","scripts.python.ci_known_incidents",str(self.observation),
             "--repo",str(self.repo),"--catalog-ref",catalog_ref or self.trusted,
             "--candidate",candidate or self.trusted],
            cwd=ROOT,env=self.env,capture_output=True,text=True,timeout=10)
        self.assertEqual(result.returncode,rc,result.stdout+result.stderr)
        payload=json.loads(result.stdout)
        self.assertFalse(payload["releaseProven"])
        self.assertFalse(payload["rerunAuthorized"])
        return payload

    def test_exact_fix_ancestry_and_unchanged_guard(self):
        sample = KNOWN["incidents"][0]["source"]
        result = self.check(sample)
        self.assertEqual(result["fixAncestry"],"ancestor-and-guard-inputs-unchanged")
        self.assertTrue(result["regressionPresent"])
        self.assertEqual(result["nextAction"],"verify-existing-regression-before-any-rerun")
        earlier = self.check(sample,candidate=self.old)
        self.assertEqual(earlier["fixAncestry"],"not-ancestor")
        self.assertFalse(earlier["regressionPresent"])

    def test_prior_fix_with_later_guard_change_requires_review(self):
        (self.repo / KNOWN["incidents"][0]["regression"]).write_text("# changed fixture guard")
        self.git("commit","-aqm","changed guard after fix")
        result = self.check(KNOWN["incidents"][0]["source"],candidate=self.git("rev-parse","HEAD"))
        self.assertEqual(result["fixAncestry"],"ancestor-but-guard-inputs-changed")
        self.assertEqual(result["nextAction"],"review-existing-fix-before-any-rerun")

    def test_future_attempt_wrong_profile_or_scope_is_unclassified(self):
        sample = KNOWN["incidents"][0]["source"]
        for key,value in [("attempt",2),("scope","wrong-stage"),("profile","aws"),("head","0"*40)]:
            with self.subTest(key=key):
                out=self.check({**sample,key:value})
                self.assertEqual(out["status"],"unclassified")
                self.assertEqual(out["nextAction"],"record-regression-with-source-proof")

    def test_config_only_and_no_work_remain_open(self):
        for entry in KNOWN["incidents"][1:]:
            with self.subTest(case=entry["id"]):
                out=self.check(entry["source"])
                self.assertEqual(out["fixAncestry"],"no-declared-fix")
                self.assertEqual(out["nextAction"],"obtain-exact-missing-evidence")
                self.assertIn("open",out["caseState"])

    def test_candidate_catalog_cannot_override_explicit_trusted_revision(self):
        (self.repo/CATALOG).write_text('{"schemaVersion":1,"incidents":[]}')
        self.git("commit","-aqm","untrusted catalog replacement")
        out=self.check(KNOWN["incidents"][0]["source"],candidate=self.git("rev-parse","HEAD"))
        self.assertEqual(out["id"],"shared-visual-preflight-omitted")
        bad=self.check(KNOWN["incidents"][0]["source"],catalog_ref=self.old,rc=2)
        self.assertEqual(bad["status"],"incomplete")


if __name__ == "__main__":
    unittest.main()
