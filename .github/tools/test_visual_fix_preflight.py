import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from visual_fix_preflight import (Blobs, SUITE_PATHS, OPERATIONS_HC_PATH, canonical_digest,
                                  dependency_hash, report, requested_blockers, targeted_plan)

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

    def add_protected(self, env, deps, source=None):
        source = source or self.first
        tree = self.git("rev-parse", source + "^{tree}")
        binding = dict(project="chromium-high-contrast", test="operations center is accessible responsive and visually stable",
                       route="/operations", state="operations-cancel", target="dialog", environmentHash=env,
                       routeStateHash="e"*64, geometryVersion=1,
                       dependencyHash=deps, fixtureVersion="synthetic-v1", pixelPolicy={"maxDiffPixelRatio": .02,"threshold": .2},
                       schedule=[{"offset":0}])
        images = []
        for stem in ("sequence-operations-cancel-overview","sequence-operations-cancel-000"):
            self.write(OPERATIONS_HC_PATH + "/" + stem + "-chromium-high-contrast-linux.png","synthetic fixture bytes")
            images.append({"name":stem + ".png","sha256":hashlib.sha256(b"synthetic fixture bytes").hexdigest()})
        review=dict(schemaVersion=1,decision="approved-sequence",sourceCommit=source,sourceTree=tree,
                    bindingSha256=canonical_digest(binding),imagesSha256=canonical_digest(images),
                    limitations="captured neutral state only; unrelated overlays and states excluded")
        path = OPERATIONS_HC_PATH + "/sequence-operations-cancel-env-" + env + "-chromium-high-contrast-linux"
        raw=json.dumps(review)
        self.write(path+".review.json",raw)
        self.write(path+".json",json.dumps(dict(schemaVersion=1,binding=binding,images=images,
                   review=dict(sourceCommit=source,sourceTree=tree,recordSha256=hashlib.sha256(raw.encode()).hexdigest()))))
        return path

    def test_protected_scope_independent_from_historical_operations(self):
        deps,_ = self.fingerprint(self.first)
        historical = SUITE_PATHS["operations"]
        self.write(historical+"/sequence-a.json",json.dumps(dict(binding=dict(project="chromium-high-contrast",state="operations-cancel",dependencyHash=deps))))
        tip=self.commit()
        receipt=report(self.root,self.first,tip)
        self.assertEqual(receipt["suites"][historical]["stale"],0)
        self.assertIn("operations-hc-protected: missing or incomplete reference inventory",requested_blockers(receipt,["operations"]))
        self.add_protected("a"*64,deps)
        self.add_protected("b"*64,deps)
        ready=self.commit()
        receipt=report(self.root,tip,ready)
        self.assertEqual(receipt["protectedOperations"]["currentEnvironments"],["a"*64,"b"*64])
        self.assertEqual(requested_blockers(receipt,["operations"]),[])
        self.assertEqual(receipt["protectedOperations"]["providerIdentity"],"not-observed")
        self.write("scripts/changed.py","new source")
        stale=self.commit()
        receipt=report(self.root,ready,stale)
        self.assertIn("operations-hc-protected: only 0 of 2 environment bindings match the current source fingerprint",requested_blockers(receipt,["operations-hc-protected"]))
        self.assertEqual(receipt["nativeVerdict"],"not-run")

    def test_protected_single_current_or_removed_environment_blocks(self):
        deps,_=self.fingerprint(self.first)
        path=self.add_protected("a"*64,deps)
        self.add_protected("b"*64,"f"*64)
        tip=self.commit()
        receipt=report(self.root,self.first,tip)
        self.assertIn("operations-hc-protected: only 1 of 2 environment bindings match the current source fingerprint",requested_blockers(receipt,["operations-hc-protected"]))
        (self.root/(path+".json")).unlink()
        (self.root/(path+".review.json")).unlink()
        receipt=report(self.root,tip,self.commit())
        failures=requested_blockers(receipt,["operations-hc-protected"])
        self.assertIn("operations-hc-protected: 1 prior environment bindings are missing",failures)
        self.assertIn("operations-hc-protected: missing or incomplete reference inventory",failures)

    def test_protected_tampered_image_and_review_fail_closed(self):
        deps,_=self.fingerprint(self.first)
        path=self.add_protected("a"*64,deps)
        baseline=self.commit()
        self.write(path+".review.json","{}")
        result = report(self.root,baseline,self.commit())
        self.assertEqual(result["protectedOperations"]["status"],"incomplete")
        self.assertEqual(requested_blockers(result,[]),[])
        self.assertIn("operations-hc-protected: visual-operations-protected-review-binding",
                      requested_blockers(result,["operations-hc-protected"]))
        self.add_protected("a"*64,deps)
        self.write(OPERATIONS_HC_PATH+"/sequence-operations-cancel-000-chromium-high-contrast-linux.png","changed")
        result=report(self.root,baseline,self.commit())
        self.assertEqual(requested_blockers(result,[]),[])
        self.assertIn("operations-hc-protected: visual-operations-protected-image-digest",
                      requested_blockers(result,["operations-hc-protected"]))

    def test_protected_shallow_history_has_scoped_actionable_blocker(self):
        deps,_=self.fingerprint(self.first)
        self.add_protected("a"*64,deps)
        self.add_protected("b"*64,deps)
        tip=self.commit()
        with tempfile.TemporaryDirectory() as scratch:
            clone=Path(scratch)/"shallow"
            subprocess.run(["git","clone","--quiet","--depth=1",self.root.as_uri(),str(clone)],check=True)
            result=report(clone,tip,tip)
        self.assertEqual(result["protectedOperations"]["status"],"incomplete")
        self.assertEqual(result["protectedOperations"]["failure"],"visual-operations-protected-history-unavailable")
        self.assertEqual(requested_blockers(result,[]),[])
        self.assertEqual(requested_blockers(result,["operations-hc-protected"]),
                         ["operations-hc-protected: full review-source Git ancestry required; use verified complete history"])

    def test_locked_gate_edits_are_separate_failures(self):
        self.write("scripts/config/complete-gate-v1.json",'{"checks":[{"id":"new"}]}')
        self.assertTrue(report(self.root,self.first,self.commit())["lockedGateChanged"])

if __name__ == "__main__":
    unittest.main()
