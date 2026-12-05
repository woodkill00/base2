import json
import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch
from ci_evidence import collect, expected_pr, registry, validated_stage, compose_history

RUN={"id":1, "run_attempt":2, "event":"schedule","conclusion":"success","head_sha":"a"*40}
RULES={"name":"Fixture","steps":["Test live-target policy","Perf smoke","Upload Playwright artifacts on failure","Retain job evidence receipt"],"uploads":{"Upload Playwright artifacts on failure":"e2e-playwright-artifacts"}}


def job(result, *steps):
    return [{"id":1,"conclusion":result,"steps":[{"number":n,"name":name,"conclusion":state}
                for n,(name,state) in enumerate(steps,1)]}]


class EvidenceTests(unittest.TestCase):
    def report(self, jobs, artifacts=None):
        return collect("woodkill00/base2", RUN, 2, RULES, jobs, artifacts)

    def test_compose_receipt_origin_and_public_shape(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "history.jsonl"
            row = {"schemaVersion": 1, "source": "a"*40, "tree": "b"*40, "run": 1,
                   "attempt": 2, "operation": "start", "commandId": "compose-up-build",
                   "composeAttempt": 1, "startedAt": "2026-12-04T00:00:00+00:00",
                   "finishedAt": "2026-12-04T00:00:07+00:00", "exitCode": 1,
                   "outcome": "failure", "category": "registry-quota"}
            self.assertEqual(compose_history(path, "a"*40, 1, 2), {"status": "missing-evidence"})
            path.write_text(json.dumps(row) + "\n")
            self.assertEqual(compose_history(path, "a"*40, 1, 2, tree="b"*40)["operations"], [row])
            self.assertEqual(compose_history(path, "a"*40, 1, 2, tree="c"*40), {"status": "invalid-evidence"})
            self.assertEqual(compose_history(path, "a"*40, 1, 3), {"status": "invalid-evidence"})
            row["secret"] = "SYNTHETIC_PRIVATE_MARKER"
            path.write_text(json.dumps(row) + "\n")
            self.assertEqual(compose_history(path, "a"*40, 1, 2), {"status": "invalid-evidence"})

    def test_compose_inventory_does_not_claim_receipt_contents(self):
        rules = {**RULES, "composeStartupInJobReceipt": True}
        old = {"id": 7, "name": "ci-evidence-job-1-1-smoke-0"}
        current = {"id": 8, "name": "ci-evidence-job-1-2-smoke-0"}
        def summary(rows):
            return collect("woodkill00/base2", RUN, 2, rules, job("success"), rows)["composeStartup"]
        self.assertEqual(summary([old])["status"], "missing-evidence")
        self.assertEqual(summary(None)["status"], "unavailable")
        self.assertEqual(summary([old, current]), {
            "scope": "exact-job-receipt-artifact", "status": "indexed",
            "artifactIds": [8], "contentsVerified": False,
        })

    def test_bounded_stage_exit_evidence(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "stage.json"
            for code, state in ((0, "success"), (19, "failure"), (124, "command-timeout")):
                data = {"stage": "exercise-fixture", "exitCode": code, "outcome": state}
                f.write_text(json.dumps(data))
                self.assertEqual(validated_stage(f, "exercise-fixture"), data)
            data["exitCode"] = 19
            f.write_text(json.dumps(data))
            with self.assertRaises(ValueError):
                validated_stage(f, "exercise-fixture")
            data["exitCode"] = 124
            data["rawOutput"] = "secret-fixture-marker"
            f.write_text(json.dumps(data))
            with self.assertRaises(ValueError):
                validated_stage(f, "exercise-fixture")

    def test_registry(self):
        workflows = {str(p.relative_to(Path(__file__).resolve().parents[2]))
                     for p in (Path(__file__).resolve().parents[2]/".github/workflows").glob("*.yml")}
        self.assertEqual(workflows,set(registry()))

    def test_workflow_green_probe_not_executed(self):
        a=self.report(job("success",("Test live-target policy","success"),("Perf smoke","skipped")),[])
        self.assertEqual(a["sourceState"],"success")
        self.assertEqual(a["jobs"][0]["steps"][1]["reason"],"live-probe-not-executed")

    def test_failure_only_not_applicable(self):
        a=self.report(job("success",("Upload Playwright artifacts on failure","skipped")),[])
        self.assertEqual(a["jobs"][0]["steps"][0]["evidence"],"producer-not-executed")

    def test_expected_upload_missing_even_when_action_green(self):
        a=self.report(job("failure",("Upload Playwright artifacts on failure","success")),[])
        self.assertEqual(a["jobs"][0]["steps"][0]["evidence"],"missing")
        self.assertEqual(a["receiptCoverage"]["status"],"gap")

    def test_dynamic_upload_is_visible_without_claiming_its_attempt(self):
        rules = {
            "name": "Fixture",
            "steps": ["Upload matrix evidence"],
            "uploadPatterns": {"Upload matrix evidence": r"fixture-(?:bash|pwsh)"},
        }
        steps = job("success", ("Upload matrix evidence", "success"))
        inventory = [{"id": 1, "name": "fixture-bash"}, {"id": 2, "name": "fixture-bash-secret"}]
        seen = collect("woodkill00/base2", RUN, 2, rules, steps, inventory)
        self.assertEqual(seen["jobs"][0]["steps"][0]["evidence"], "origin-unverified")
        self.assertEqual([a["id"] for a in seen["artifacts"]], [1])
        self.assertIsNone(seen["artifacts"][0]["declaredAttempt"])
        absent = collect("woodkill00/base2", RUN, 2, rules, steps, inventory[1:])
        self.assertEqual(absent["jobs"][0]["steps"][0]["evidence"], "missing")

    def test_startup_cancellation(self):
        self.assertEqual(self.report([],[])["jobsState"],"no-jobs-observed")
        self.assertEqual(self.report(job("cancelled"),[])["jobs"][0]["execution"],"no-steps-observed")
        self.assertEqual(self.report(job("cancelled",("Perf smoke","cancelled")),[])["jobs"][0]["execution"],"started")

    def test_timeout(self):
        a=self.report(job("timed_out",("Perf smoke","timed_out")),[])
        self.assertEqual(a["jobs"][0]["steps"][0]["state"],"timed_out")

    def test_partial_rerun_cannot_use_earlier_attempt(self):
        steps=job("success",("Retain job evidence receipt","success"))
        old=[{"id":1,"name":"ci-evidence-job-1-1-foo-0","expired":False}]
        a=self.report(steps,old)
        self.assertIsNone(a["artifacts"][0]["declaredAttempt"])
        self.assertEqual(a["receiptCoverage"]["status"],"gap")
        both=old+[{"id":2,"name":"ci-evidence-job-1-2-foo-0","expired":False}]
        self.assertEqual(self.report(steps,both)["receiptCoverage"]["status"],"checked")

    def test_expired_and_unavailable(self):
        steps=job("failure",("Upload Playwright artifacts on failure","failure"))
        a=self.report(steps,[{"id":1,"name":"e2e-playwright-artifacts","expired":True}])
        self.assertEqual(a["jobs"][0]["steps"][0]["evidence"],"expired")
        self.assertEqual(self.report(steps)["jobs"][0]["steps"][0]["evidence"],"unavailable")
        self.assertEqual(self.report(None)["jobsState"],"unavailable")

    def test_untrusted_text_is_not_projected(self):
        a=self.report(job("failure",("unsafe-untrusted-secret-fixture","unsafe-untrusted-secret-fixture")),
                      [{"id":1,"name":"unsafe-untrusted-secret-fixture","expired":False}])
        self.assertNotIn("unsafe-untrusted",json.dumps(a))
        self.assertEqual(a["jobs"][0]["steps"][0]["state"],"unknown")

    def test_chaos_placeholder_is_not_a_chaos_pass(self):
        a=collect("woodkill00/base2", RUN, 2, {"name":"ci-chaos","steps":["Print guidance"]},
                  job("success",("Print guidance","success")),[])
        self.assertEqual(a["jobs"][0]["steps"][0]["checkExecution"],"placeholder-no-chaos-executed")

    def test_expected_pr_distinguishes_missing_association(self):
        with patch("ci_evidence.api",side_effect=[{"number":2,"head":{"sha":"a"*40}},
                    [{"id":3,"head_sha":"a"*40,"path":".github/workflows/ci-e2e.yml","pull_requests":[{"number":2}]}]]):
            a=expected_pr("woodkill00/base2",2)
        self.assertEqual(a["workflows"]["CI (e2e)"],{"state":"observed","runIds":[3]})
        self.assertEqual(a["workflows"]["CI (backend)"]["state"],"not-observed")


if __name__ == "__main__":
    unittest.main()
