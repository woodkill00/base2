import copy
import json
import tempfile
import unittest
from pathlib import Path
from contextlib import redirect_stdout, redirect_stderr
import io

from ci_recovery_shadow import Invalid, digest
from bounded_recovery_action import main, plan

NOW = "2026-12-07T00:05:00Z"


def rebind(d):
    f, v, b = d["firstFailure"], d["view"], d["build"]
    if b is not None:
        b["manifestSha256"] = digest(b["manifest"])
        f["buildManifestSha256"] = b["manifestSha256"]
        b["receipt"]["manifestSha256"] = b["manifestSha256"]
        r = b["receipt"]
        r["receiptSha256"] = digest({k: v for k, v in r.items() if k != "receiptSha256"})
    f["receiptSha256"] = digest({k: x for k, x in f.items() if k != "receiptSha256"})
    v["firstFailedReceiptSha256"] = f["receiptSha256"]
    v["receiptSha256"] = f["receiptSha256"]
    a = v["action"]
    if a is not None:
        a["receiptSha256"] = digest({
            "target": v["target"], "check": v["check"], "provider": v["provider"],
            "run": v["latestRun"], "attempt": v["latestAttempt"], "allocation": v["latestAllocation"],
            **{field: val for field, val in a.items() if field != "receiptSha256"},
        })


def fixture(provider="github-actions"):
    target = {"repo": "woodkill00/base2", "head": "a" * 40, "tree": "b" * 40, "base": "c" * 40}
    check = {"workflow": "frontend", "job": "workspace", "check": "mobile-webkit"}
    d = {
        "version": 1, "target": target, "check": check,
        "policy": {"provider": provider, "buildKey": "frontend-build", "inputSha256": "d" * 64,
                   "minimumReuseSeconds": 900, "retryEnabled": True, "actionScope": "single_check"},
        "view": {"target": copy.deepcopy(target), "check": copy.deepcopy(check), "provider": provider,
                 "complete": True, "claimLedgerComplete": True, "observedAt": "2026-12-07T00:04:00Z", "planAt": NOW,
                 "latestRun": "consumer:1", "latestAttempt": 1, "latestAllocation": "allocation:1",
                 "state": "terminal", "outcome": "runner_evicted",
                 "action": {"intentScope": "single_check", "affectedChecks": [copy.deepcopy(check)],
                            "verifiedAt": "2026-12-07T00:04:00Z"}},
        "firstFailure": {"target": copy.deepcopy(target), "check": copy.deepcopy(check), "provider": provider,
                         "run": "consumer:1", "attempt": 1, "allocation": "allocation:1",
                         "code": "runner_evicted", "evidenceKind": "provider_runner_event",
                         "testStarted": False, "observedAt": "2026-12-07T00:03:00Z"},
        "build": {
            "manifest": {"target": copy.deepcopy(target), "provider": provider, "buildKey": "frontend-build",
                         "run": "producer:2", "attempt": 2, "allocation": "build-slot",
                         "inputSha256": "d" * 64, "artifactId": "artifact:1", "artifactSha256": "e" * 64,
                         "sizeBytes": 1156, "createdAt": "2026-12-07T00:01:00Z",
                         "expiresAt": "2026-12-07T02:00:00Z"},
            "receipt": {"provider": provider, "artifactId": "artifact:1", "artifactSha256": "e" * 64,
                        "sizeBytes": 1156, "verifiedAt": "2026-12-07T00:04:00Z", "availability": "verified",
                        "run": "producer:2", "attempt": 2, "allocation": "build-slot",
                        "producerConclusion": "success", "producerReceiptSha256": "f" * 64},
        },
        "claim": None,
    }
    rebind(d)
    return d


class TestBoundedRecovery(unittest.TestCase):
    def assertStopped(self, result, reason):
        self.assertEqual(result["next"], reason)
        self.assertIsNone(result["retryIntent"])
        self.assertFalse(result["requiredVerdictChanged"])

    def test_binding_from_original_successful_build_and_non_dispatching_output(self):
        for provider in ("github-actions", "independent-ci"):
            with self.subTest(provider=provider):
                d = fixture(provider)
                before = copy.deepcopy(d)
                r = plan(d)
                self.assertEqual(d, before)
                self.assertEqual(r["next"], "reserve_one_retry_for_review")
                self.assertEqual(r["firstFailure"], d["firstFailure"])
                i = r["retryIntent"]
                self.assertFalse(i["dispatch"])
                self.assertEqual(i["artifactId"], "artifact:1")
                self.assertEqual(i["artifactSha256"], "e" * 64)
                self.assertEqual(i["buildProducer"]["attempt"], 2)
                self.assertEqual(i["retryOf"]["attempt"], 1)
                self.assertEqual(i["affectedChecks"], [d["check"]])
                self.assertEqual(i["actionReceiptSha256"], d["view"]["action"]["receiptSha256"])

    def test_only_verified_pretest_runner_failure_qualifies(self):
        for outcome, kind, started in (
            ("test_failure", "check_result", True), ("reference_failure", "check_result", True),
            ("test_timeout", "check_result", True), ("wrong_runner", "provider_runner_event", False),
            ("provider_cancelled", "provider_runner_event", False),
            ("runner_evicted", "unknown", False), ("runner_lost", "provider_runner_event", True),
        ):
            with self.subTest(outcome=outcome, kind=kind, started=started):
                d = fixture()
                d["firstFailure"].update(code=outcome, evidenceKind=kind, testStarted=started)
                d["view"]["outcome"] = outcome
                rebind(d)
                r = plan(d)
                self.assertStopped(r, "manual_diagnosis_keep_verdict")
                self.assertEqual(r["firstFailure"], d["firstFailure"])

    def test_real_test_failure_remains_first_even_after_a_pass(self):
        d = fixture()
        d["firstFailure"].update(code="test_failure", evidenceKind="check_result", testStarted=True)
        d["view"].update(latestRun="consumer:2", latestAttempt=2, latestAllocation="allocation:2", outcome="passed")
        rebind(d)
        d["view"]["receiptSha256"] = "1" * 64
        r = plan(d)
        self.assertStopped(r, "manual_diagnosis_keep_verdict")
        self.assertEqual(r["firstFailure"]["code"], "test_failure")

    def test_unrelated_dependents_never_plan_an_action(self):
        variants = ["missing", "stale", "explicitly-unsupported", "duplicate", "another-check", "deployment"]
        for variant in variants:
            d = fixture()
            a = d["view"]["action"]
            if variant == "missing":
                d["view"]["action"] = None
            elif variant == "stale":
                a["verifiedAt"] = "2026-12-07T00:01:00Z"
            elif variant == "explicitly-unsupported":
                a["intentScope"] = "unsupported"
            elif variant == "duplicate":
                a["affectedChecks"].append(copy.deepcopy(d["check"]))
            else:
                a["affectedChecks"].append({"workflow": variant, "job": "release", "check": "production"})
            rebind(d)
            with self.subTest(variant=variant):
                self.assertStopped(plan(d), "cannot_prove_exact_action_closure")

    def test_missing_wrong_attempt_expired_unverified_or_stale_build_cannot_be_reused(self):
        for variant in ("missing", "wrong-tree", "wrong-build-key", "wrong-input", "new-attempt", "expired",
                        "wrong-size", "wrong-digest", "producer-red", "not-available", "old-verification",
                        "insufficient-retention", "made-later"):
            d = fixture()
            m, r = d["build"]["manifest"], d["build"]["receipt"]
            if variant == "missing":
                d["build"] = None
            elif variant == "wrong-tree":
                m["target"]["tree"] = "e" * 40
            elif variant == "wrong-build-key":
                m["buildKey"] = "other-build"
            elif variant == "wrong-input":
                m["inputSha256"] = "1" * 64
            elif variant == "new-attempt":
                r["attempt"] += 1
            elif variant == "expired":
                m["expiresAt"] = "2026-12-07T00:04:00Z"
            elif variant == "wrong-size":
                r["sizeBytes"] += 1
            elif variant == "wrong-digest":
                r["artifactSha256"] = "1" * 64
            elif variant == "producer-red":
                r["producerConclusion"] = "failure"
            elif variant == "not-available":
                r["availability"] = "unavailable"
            elif variant == "old-verification":
                d["view"]["planAt"] = "2026-12-07T00:09:00Z"
                r["verifiedAt"] = "2026-12-07T00:03:00Z"
            elif variant == "insufficient-retention":
                m["expiresAt"] = "2026-12-07T00:20:00Z"
            else:
                m["createdAt"] = "2026-12-07T00:04:00Z"
            rebind(d)
            with self.subTest(variant=variant):
                self.assertStopped(plan(d), "retain_verified_exact_build_first")

    def test_build_mismatch_with_original_first_failure_fails_closed(self):
        d = fixture()
        f = copy.deepcopy(d["firstFailure"])
        d["build"]["manifest"]["artifactId"] = "replacement"
        d["build"]["receipt"]["artifactId"] = "replacement"
        rebind(d)
        d["firstFailure"] = f
        d["view"]["receiptSha256"] = d["view"]["firstFailedReceiptSha256"] = f["receiptSha256"]
        self.assertStopped(plan(d), "retain_verified_exact_build_first")

    def test_claim_blocks_unresolved_or_consumed_and_key_is_stable(self):
        d = fixture()
        one = plan(d)["retryIntent"]["intentId"]
        self.assertEqual(plan(fixture("independent-ci"))["retryIntent"]["intentId"], one)
        missing = copy.deepcopy(d)
        missing["view"]["claimLedgerComplete"] = False
        self.assertStopped(plan(missing), "reconcile_retry_claim")
        d["build"]["manifest"]["artifactId"] = "replacement"
        d["build"]["receipt"]["artifactId"] = "replacement"
        rebind(d)
        self.assertEqual(plan(d)["retryIntent"]["intentId"], one)
        for state in ("reserved", "ambiguous", "dispatched", "consumed"):
            d["claim"] = {"intentId": one, "state": state, "recordedAt": "2026-12-07T00:04:00Z"}
            expected = "reconcile_retry_claim" if state in {"reserved", "ambiguous"} else "retry_budget_consumed"
            self.assertStopped(plan(d), expected)
            self.assertEqual(plan(d)["firstFailure"], d["firstFailure"])

    def test_wrong_claim_or_corruption_refused(self):
        for variant in ("claim", "failure", "build", "action"):
            d = fixture()
            if variant == "claim":
                d["claim"] = {"intentId": "1" * 64, "state": "consumed", "recordedAt": NOW}
            elif variant == "failure":
                d["firstFailure"]["receiptSha256"] = "1" * 64
            elif variant == "build":
                d["build"]["manifestSha256"] = "1" * 64
            else:
                d["view"]["action"]["receiptSha256"] = "1" * 64
            with self.subTest(variant=variant), self.assertRaises(Invalid):
                plan(d)

    def test_fresh_view_in_progress_and_attempt_ambiguity(self):
        for variant, expected in [
            ("missing", "refresh_exact_provider_evidence"), ("stale", "refresh_exact_provider_evidence"),
            ("wrong-base", "refresh_exact_provider_evidence"), ("queued", "wait_for_inflight_observation"),
            ("latest-differs", "reconcile_observed_attempt_before_retry"),
            ("first-differs", "preserve_exact_first_failure"),
        ]:
            d = fixture()
            v = d["view"]
            if variant == "missing":
                v["complete"] = False
            elif variant == "stale":
                v["planAt"] = "2026-12-07T00:10:00Z"
            elif variant == "wrong-base":
                v["target"]["base"] = "f" * 40
            elif variant == "queued":
                v["state"] = "queued"
            elif variant == "latest-differs":
                v["latestAllocation"] = "new:attempt"
            rebind(d)
            if variant == "queued":
                v["receiptSha256"] = v["outcome"] = None
            if variant == "first-differs":
                v["firstFailedReceiptSha256"] = "1" * 64
            with self.subTest(variant=variant):
                self.assertStopped(plan(d), expected)

    def test_entry_point_rejects_duplicate_json_and_returns_only_plan(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "fixture.json"
            p.write_text(json.dumps(fixture()))
            stdout = io.StringIO()
            with redirect_stdout(stdout):
                self.assertEqual(main([str(p)]), 0)
            self.assertFalse(json.loads(stdout.getvalue())["retryIntent"]["dispatch"])
            p.write_text('{"version":1,"version":1}')
            err = io.StringIO()
            with redirect_stderr(err):
                self.assertEqual(main([str(p)]), 2)
            self.assertEqual(err.getvalue().strip(), "invalid-evidence: duplicate-json-key")


if __name__ == "__main__":
    unittest.main()
