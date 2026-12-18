import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from visual_fix_preflight import Blobs, SUITE_PATHS, dependency_hash, report, requested_blockers, targeted_plan

class PreflightTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.git("init", "-q")
        self.git("config", "user.email", "visual-fixture@example.invalid")
        self.git("config", "user.name", "Visual fixture")
        self.write("react-app/src/example.ts", "example bytes")
        self.write("scripts/changed.py", "script inputs")
        self.write(".github/tools/report.py", "excluded diagnostics")
        self.write("scripts/config/complete-gate-v1.json", '{"checks":[]}')
        self.first = self.commit()

    def git(self,*args):
        return subprocess.check_output(["git","-C",self.root,*args],text=True).strip()

    def write(self,path,value):
        p=self.root/path
        p.parent.mkdir(parents=True,exist_ok=True)
        p.write_text(value)

    def commit(self):
        self.git("add",".")
        self.git("commit","-qm","fixture")
        return self.git("rev-parse","HEAD")

    def fingerprint(self,commit):
        with Blobs(self.root) as reader:
            return dependency_hash(self.root,commit,reader)

    def test_native_paths_and_excluded_receipts(self):
        initial, count = self.fingerprint(self.first)
        expect = "\n".join(f"{p}:{hashlib.sha256(t.encode()).hexdigest()}" for p,t in
                           [("../scripts/changed.py","script inputs"),("../scripts/config/complete-gate-v1.json",'{"checks":[]}'),("src/example.ts","example bytes")])
        self.assertEqual(initial,hashlib.sha256(expect.encode()).hexdigest())
        self.assertEqual(count,3)
        self.write("react-app/e2e/media/media-release.spec.ts-snapshots/sequence-ref.json","{}")
        self.write(".github/tools/report.py","different")
        self.assertEqual(self.fingerprint(self.commit()),(initial,count))

    def test_drift_detected_before_any_browser(self):
        initial,_ = self.fingerprint(self.first)
        binding=dict(project="chromium-desktop",state="media-picker",dependencyHash=initial)
        self.write("react-app/e2e/media/media-release.spec.ts-snapshots/sequence-a.json",
                   json.dumps(dict(binding=binding)))
        baseline=self.commit()
        self.write("scripts/changed.py","different")
        candidate=self.commit()
        outcomes=report(self.root,baseline,candidate)
        scope=outcomes["suites"]["react-app/e2e/media/media-release.spec.ts-snapshots"]
        self.assertEqual(scope["newlyStale"],1)
        self.assertEqual(scope["alreadyStale"],0)
        self.assertIn("public-journeys",outcomes["affectedLanes"])
        self.assertEqual(outcomes["nativeVerdict"],"not-run")
        self.assertEqual(outcomes["runtime"],"not-observed")

    def test_matching_alternate_prevents_false_stale_flag(self):
        deps,_ = self.fingerprint(self.first)
        snap="react-app/e2e/media/media-release.spec.ts-snapshots"
        binding=dict(project="chromium-desktop",state="media-picker",dependencyHash="c"*64)
        self.write(snap+"/sequence-a.json",json.dumps(dict(binding=binding)))
        self.write(snap+"/sequence-a-alt.json",json.dumps(dict(binding={**binding,"dependencyHash":deps})))
        tip=self.commit()
        self.assertFalse(report(self.root,self.first,tip)["staleScopes"])

    def test_blocks_only_selected_stage_and_fails_closed_on_missing_inventory(self):
        receipt = {"suites": {
            SUITE_PATHS["media"]: {"scopes":35, "stale":2},
            SUITE_PATHS["workspace"]: {"scopes":24, "stale":0},
        }}
        self.assertEqual(requested_blockers(receipt,["workspace"]),[])
        failures=requested_blockers(receipt,["media","operations"])
        self.assertIn("media: 2 of 35 scopes have stale source fingerprints",failures)
        self.assertIn("operations: missing or incomplete reference inventory",failures)

    def test_same_count_does_not_hide_an_approved_scope_replacement(self):
        deps, _ = self.fingerprint(self.first)
        snap = SUITE_PATHS["workspace"]
        name = snap + "/sequence-fixture.json"
        binding = dict(project="chromium-desktop", state="old-view", dependencyHash=deps)
        self.write(name, json.dumps(dict(binding=binding)))
        baseline = self.commit()
        self.write(name, json.dumps(dict(binding={**binding, "state": "new-view"})))
        result = report(self.root, baseline, self.commit())
        self.assertEqual(result["suites"][snap]["scopes"], 1)
        self.assertFalse(result["staleScopes"])
        self.assertEqual(result["missingApprovedScopes"], [snap + "/chromium-desktop/old-view"])
        self.assertIn("workspace: 1 approved reference scopes are missing",
                      requested_blockers(result, ["workspace"]))
        self.assertEqual(requested_blockers(result, []), [])

    def test_adding_compatible_profile_keeps_approved_scope(self):
        deps, _ = self.fingerprint(self.first)
        snap = SUITE_PATHS["public-journeys"]
        binding = dict(project="webkit", state="fixture", dependencyHash=deps)
        self.write(snap + "/sequence-old.json", json.dumps(dict(binding=binding)))
        baseline = self.commit()
        self.write(snap + "/sequence-new.json", json.dumps(dict(binding=binding)))
        result = report(self.root, baseline, self.commit())
        self.assertFalse(result["missingApprovedScopes"])
        self.assertEqual(requested_blockers(result, ["public-journeys"]), [])

    def test_plan_separates_required_native_and_archive_only(self):
        r=targeted_plan(["media","operations","live-approved-volcano-home"],
                        {"media-library-visual-release","media-library-contract","media-library-plan",
                         "operations-visual-contract"})
        self.assertEqual(r["media"]["requiredNative"],("media-library-visual-release",))
        self.assertEqual(r["operations"]["requiredNative"],())
        self.assertIn("separately authorized",r["live-approved-volcano-home"]["separateNative"])
        self.assertTrue(all(v["observedVerdict"]=="not-run" for v in r.values()))
        self.assertTrue(all(not v["missingGateInventory"] for v in r.values()))

    def test_locked_gate_edits_are_separate_failures(self):
        self.write("scripts/config/complete-gate-v1.json",'{"checks":[{"id":"new"}]}')
        self.assertTrue(report(self.root,self.first,self.commit())["lockedGateChanged"])

if __name__ == "__main__":
    unittest.main()
