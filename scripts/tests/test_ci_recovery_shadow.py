"""Replay the documented Base2 incidents without provider access."""
from __future__ import annotations

import copy
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

PILOT = Path(__file__).resolve().parents[1] / "python" / "ci_recovery_shadow.py"
spec = importlib.util.spec_from_file_location("ci_recovery_shadow", PILOT)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
BASE = {
    "repo": "woodkill00/base2",
    "head": "323a23ed8b075f583f0260049f1e66a1a42f3b42",
    "tree": "feda77054f76d2bc4e603e959434cab6157080da",
    "base": "f8ee26a36628b4f04edc89de563d1c1f95304fcb",
}
KEY = {"workflow": "frontend", "job": "frontend", "check": "volcano-journeys"}
MEDIA = {"workflow": "native-visual", "job": "visual-review", "check": "media"}
GATE = {"workflow": "complete-gate", "job": "complete-gate", "check": "workspace-visual-release"}


def input_doc(*requirements):
    return {
        "version": 1,
        "policy": {"target": dict(BASE), "requirements": list(requirements) or [requirement()]},
        "providerView": {"target": dict(BASE), "complete": True,
                         "observedAt": "2026-12-05T23:54:00Z", "planAt": "2026-12-05T23:55:00Z"},
        "observations": [], "claims": [], "progress": [],
    }


def requirement(key=KEY, **kwargs):
    return {**key, "owner": "base2-ci", "required": True, "runners": ["azure-linux"],
            "minCaptures": 0, "retryLimit": 1, "dependsOn": [], **kwargs}


def observation(key=KEY, *, outcome="passed", code="completed", run="47576870176", attempt=1,
                allocation="145852086022", runner="azure-linux", state="terminal", executed=True,
                captures=0, artifact="available", observed="2026-12-05T23:53:00Z"):
    val = {"target": dict(BASE), **key, "provider": "github-actions", "run": run,
           "attempt": attempt, "allocation": allocation, "runner": runner}
    receipt = ({**val, "outcome": outcome, "code": code, "executed": executed,
                "captures": captures, "artifactSha256": "1" * 64} if state == "terminal" else None)
    return {**val, "state": state, "artifact": artifact, "startedAt": "2026-12-05T22:26:00Z",
            "observedAt": observed, "receipt": receipt, "receiptSha256": mod.digest(receipt) if receipt else None}


class ReplayTests(unittest.TestCase):
    def result(self, doc):
        return mod.plan(doc)["checks"][0]

    def test_workspace_timeout_preserved_and_progress_is_observation_only(self):
        doc = input_doc(requirement(GATE))
        row = observation(GATE, outcome="timeout", code="outer_timeout",
                          run="47513527438", allocation="145653914991")
        doc["observations"] = [row]
        event = {k: row[k] for k in ("target", *mod.KEY_FIELDS, "provider", "run", "attempt", "allocation")}
        doc["progress"] = [{**event, "sequence": 10, "phase": "check-started", "observedAt": "2026-12-05T23:30:01Z"}]
        ret = self.result(doc)
        self.assertEqual(ret["next"], "diagnose_before_retest")
        self.assertEqual(ret["firstFailure"]["code"], "outer_timeout")
        self.assertEqual(ret["lastObservedProgress"]["sequence"], 10)
        doc["observations"] = [observation(GATE, state="running", run="47513527438", allocation="145653914991")]
        self.assertEqual(self.result(doc)["next"], "wait")
        doc["progress"] = []
        self.assertFalse(mod.plan(doc)["allRequiredEvidenceObserved"])

    def test_media_one_intent_four_allocations_no_false_green(self):
        doc = input_doc(requirement(MEDIA, runners=["aws-linux"], minCaptures=1))
        wrong = [observation(MEDIA, outcome="wrong_runner", code="wrong_runner", run="47539317611",
                             attempt=2, allocation=str(a), runner="azure-linux", executed=False)
                 for a in (145745717592, 145745718098, 145745718206)]
        real = observation(MEDIA, outcome="reference_failure", code="invalid_reference_set",
                           run="47539317611", attempt=2, allocation="145745716889",
                           runner="aws-linux", captures=165)
        intent = {"target": BASE, **MEDIA, "slot": 1, "recordedAt": "2026-12-05T22:24:00Z",
                  "run": "47539317611", "attempt": 2,
                  "intentId": mod.digest({"target": BASE, "check": MEDIA, "slot": 1})}
        doc["observations"] = wrong + [real, copy.deepcopy(real)]
        doc["claims"] = [intent, copy.deepcopy(intent)]
        got = self.result(doc)
        self.assertEqual(got["observedAllocations"], 4)
        self.assertEqual(got["claimStates"], ["adopted"])
        self.assertEqual(got["state"], "reference_failure")
        self.assertEqual(got["next"], "diagnose_before_retest")

    def test_retry_replay_waits_if_intent_has_no_ack_and_adopts_once_bound(self):
        doc = input_doc()
        row = observation(outcome="setup_transient", code="known_transient_setup", executed=False)
        doc["observations"] = [row]
        first = self.result(doc)
        self.assertEqual(first, self.result(json.loads(json.dumps(doc))))
        self.assertEqual(first["next"], "recommend_targeted_retry")
        claim = {**first["recommendation"], "run": None, "attempt": None,
                 "recordedAt": "2026-12-05T23:53:05Z"}
        doc["claims"] = [claim]
        self.assertEqual(self.result(doc)["next"], "reconcile_claim")
        doc["observations"].append(observation(attempt=2, allocation="145869405157", state="running"))
        self.assertEqual(self.result(doc)["next"], "wait")
        claim.update(run="47576870176", attempt=2)
        doc["observations"][-1] = observation(attempt=2, allocation="145869405157", outcome="canceled",
                                               code="provider_canceled", executed=False)
        self.assertEqual(self.result(doc)["next"], "retry_budget_exhausted")

    def test_original_webkit_error_preserved_after_official_retry(self):
        doc = input_doc()
        fail = observation(outcome="test_failure", code="webkit_navigation", observed="2026-12-05T22:53:00Z")
        doc["observations"] = [fail, observation(attempt=2, allocation="145869405157")]
        got = self.result(doc)
        self.assertTrue(mod.plan(doc)["allRequiredEvidenceObserved"])
        self.assertEqual(got["firstFailure"]["allocation"], "145852086022")
        self.assertEqual(got["firstFailure"]["receiptSha256"], fail["receiptSha256"])

    def test_required_skip_and_missing_expired_tampered_are_not_green(self):
        cases = [observation(artifact=a) for a in ("missing", "expired", "invalid")]
        cases += [observation(outcome="skipped", code="not_executed", executed=False)]
        forged = observation()
        forged["receipt"]["attempt"] = 2
        forged["receiptSha256"] = mod.digest(forged["receipt"])
        cases += [forged]
        for obs in cases:
            with self.subTest(obs=obs):
                doc = input_doc()
                doc["observations"] = [obs]
                self.assertFalse(mod.plan(doc)["allRequiredEvidenceObserved"])
                self.assertEqual(self.result(doc)["next"], "collect_or_reconcile_evidence")
        doc = input_doc(requirement(minCaptures=1))
        doc["observations"] = [observation(captures=0)]
        self.assertEqual(self.result(doc)["state"], "missing_evidence")

    def test_unregistered_setup_and_new_source_never_recommend(self):
        doc = input_doc()
        doc["observations"] = [observation(MEDIA), observation(outcome="canceled", code="provider_canceled")]
        self.assertEqual(self.result(doc)["next"], "resolve_unregistered_scope")
        doc["observations"].pop(0)
        doc["providerView"]["target"]["head"] = "b" * 40
        self.assertEqual(self.result(doc)["next"], "reconcile_provider")
        doc["providerView"]["target"] = dict(BASE)
        doc["providerView"]["planAt"] = "2026-12-06T00:01:00Z"
        self.assertEqual(self.result(doc)["next"], "reconcile_provider")

    def test_dependency_and_missing_owner(self):
        doc = input_doc(requirement(dependsOn=[MEDIA]), requirement(MEDIA, owner=None))
        doc["observations"] = [observation(outcome="canceled", code="provider_canceled", executed=False)]
        rows = {r["check"]: r for r in mod.plan(doc)["checks"]}
        self.assertEqual(rows["volcano-journeys"]["next"], "wait_for_dependencies")
        self.assertEqual(rows["media"]["next"], "assign_owner")

    def test_late_callback_does_not_replace_new_attempt_and_duplicate_conflict_stops(self):
        doc = input_doc()
        newer = observation(attempt=2, allocation="145869405157")
        earlier = observation(outcome="test_failure", code="assertion")
        doc["observations"] = [newer, earlier, copy.deepcopy(earlier)]
        self.assertEqual(self.result(doc)["state"], "passed")
        conflict = copy.deepcopy(earlier)
        conflict["artifact"] = "expired"
        doc["observations"].append(conflict)
        with self.assertRaisesRegex(mod.Invalid, "conflicting-allocation"):
            mod.plan(doc)

    def test_labeled_skip_is_not_the_required_gate(self):
        doc = input_doc(requirement(GATE))
        obs = observation(GATE, run="47539317708", outcome="skipped",
                          code="not_executed", executed=False)
        doc["observations"] = [obs]
        self.assertFalse(mod.plan(doc)["allRequiredEvidenceObserved"])
        self.assertEqual(self.result(doc)["next"], "collect_or_reconcile_evidence")

    def test_overlapping_active_allocation_blocks_a_suggestion(self):
        doc = input_doc()
        doc["observations"] = [
            observation(state="running", run="47576870175"),
            observation(outcome="setup_transient", code="known_transient_setup", executed=False),
        ]
        self.assertEqual(self.result(doc)["next"], "wait")

    def test_progress_reordered_without_discarding_and_stale_source_ignored(self):
        doc = input_doc()
        o = observation(state="running")
        stale = observation()
        stale["target"]["head"] = "b" * 40
        doc["observations"] = [stale, o]
        event = {k: o[k] for k in ("target", *mod.KEY_FIELDS, "provider", "run", "attempt", "allocation")}
        old = {**event, "sequence": 1, "phase": "setup", "observedAt": "2026-12-05T23:30:00Z"}
        new = {**event, "sequence": 2, "phase": "check-started", "observedAt": "2026-12-05T23:31:00Z"}
        doc["progress"] = [new, old, new]
        self.assertEqual(self.result(doc)["lastObservedProgress"]["sequence"], 2)
        self.assertEqual(mod.plan(doc)["staleObservations"], 1)
        self.assertFalse(mod.plan(doc)["allRequiredEvidenceObserved"])
        old["observedAt"] = "2026-12-05T23:32:00Z"
        with self.assertRaisesRegex(mod.Invalid, "progress-time-regressed"):
            mod.plan(doc)

    def test_history_preflight_detects_shallow_first(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            repo = root / "repo"
            clone = root / "clone"
            def git(*argv, cwd=root):
                return subprocess.check_output(["git", *argv], text=True, cwd=cwd).strip()
            git("init", "-q", str(repo))
            for msg in ("proof", "later"):
                git("-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                    "commit", "-q", "--allow-empty", "-m", msg, cwd=repo)
            head, tree, source = git("rev-parse", "HEAD", "HEAD^{tree}", "HEAD^", cwd=repo).splitlines()
            git("clone", "-q", "--depth=1", repo.as_uri(), str(clone))
            with self.assertRaisesRegex(mod.Invalid, "review-ancestry-unverified"):
                mod.provenance(clone, head, tree, source)
            git("fetch", "-q", "--unshallow", cwd=clone)
            self.assertEqual(mod.provenance(clone, head, tree, source)["provenance"], "verified")
            with self.assertRaisesRegex(mod.Invalid, "source-tree-unverified"):
                mod.provenance(clone, head, "1" * 40, source)

    def test_cli_and_safe_error_without_raw_input(self):
        with tempfile.TemporaryDirectory() as name:
            path = Path(name) / "document.json"
            path.write_text(json.dumps(input_doc()))
            ok = subprocess.run([sys.executable, str(PILOT), str(path)], capture_output=True, text=True)
            self.assertEqual(ok.returncode, 0)
            self.assertEqual(json.loads(ok.stdout)["mode"], "advisory-only")
            path.write_text('{"unsafe-raw-value":1,"unsafe-raw-value":2}')
            bad = subprocess.run([sys.executable, str(PILOT), str(path)], capture_output=True, text=True)
            self.assertEqual(bad.returncode, 2)
            self.assertNotIn("unsafe-raw-value", bad.stderr)


if __name__ == "__main__":
    unittest.main()
