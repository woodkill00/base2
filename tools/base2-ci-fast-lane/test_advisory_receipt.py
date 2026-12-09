import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from advisory_receipt import COUNTS, PHASES, first_failure, identity, read_projection, receipt
from matrix_receipt import TITLES


class AdvisoryReceiptTests(unittest.TestCase):
    bound = dict(source="a"*40, base="b"*40, tree="c"*40, run=42, attempt=2)
    good = ["success"] * len(PHASES)

    def test_success_is_candidate_attempt_bound_and_allowlisted(self):
        proof = {**self.bound, "artifactSha256": "sha256:"+"d"*64, "checks": COUNTS,
                 "raw": "https://example.test/private"}
        output = receipt(self.bound, self.good, proof, "success")
        self.assertEqual((output["result"], output["checks"]), ("passed", COUNTS))
        self.assertNotIn("private", json.dumps(output))
        for tampered in ({"run": 1}, {"attempt": 1}, {"source": "d"*40},
                         {"tree": "d"*40}, {"checks": []}, {"artifactSha256": "private"}):
            self.assertEqual(receipt(self.bound, self.good, {**proof, **tampered}, "success")["reason"],
                             "invalid-browser-evidence")

    def test_first_failure_is_an_executed_known_case(self):
        specs = [{"file": "/private/workspace-release.spec.ts", "title": next(iter(TITLES["workspace"])),
                  "tests": [{"projectName": profile, "results": [
                      {"workerIndex": worker, "status": "failed", "stderr": "private"}]}
                      for profile, worker in (("chromium-tablet", -1), ("chromium-desktop", 0),
                                              ("chromium-compact", 1))]}]
        report = {"suites": [{"specs": specs}]}
        chosen = first_failure("workspace", report)
        self.assertEqual(chosen, {"caseId": "workspace-1", "browserProfile": "chromium-desktop"})
        output = receipt(self.bound, self.good[:-1]+["failure"], {"firstFailure": chosen}, "failure")
        self.assertEqual(output["firstFailure"], chosen)
        self.assertNotIn("private", json.dumps(output))
        specs[0]["tests"].append(specs[0]["tests"][0])
        with self.assertRaises(ValueError):
            first_failure("workspace", report)

    def test_false_source_or_untrusted_projection_fail_closed(self):
        bad = identity(dict(EXPECTED_HEAD="private", GITHUB_RUN_ID="42", GITHUB_RUN_ATTEMPT="2"),
                       lambda *_: self.fail("Invalid source reached git"))
        self.assertIsNone(bad["source"])
        self.assertEqual(receipt(bad, ["skipped"]*len(PHASES), {}, "failure")["reason"],
                         "source-validation")
        for row in ({"reason": "private"}, {"firstFailure": {"caseId": "media-1",
                    "browserProfile": "chromium-tablet"}}, {"firstFailure": {"caseId": []}}):
            self.assertEqual(receipt(self.bound, self.good[:-1]+["failure"], row, "failure")["reason"],
                             "browser-incomplete")
        with tempfile.TemporaryDirectory() as temp:
            file = Path(temp, "report")
            for malformed in ("[]", "{", "x"*4097):
                file.write_text(malformed)
                self.assertEqual(read_projection(file), {})
            file.write_text('{"reason":"timeout"}')
            link = Path(temp, "link")
            link.symlink_to(file)
            self.assertEqual(read_projection(link), {})

    def test_identity_and_early_setup_failure(self):
        env = dict(EXPECTED_HEAD="a"*40, GITHUB_SHA="a"*40, EXPECTED_BASE="b"*40,
                   GITHUB_RUN_ID="42", GITHUB_RUN_ATTEMPT="2")
        values = {"HEAD": "a"*40, "refs/remotes/origin/main": "b"*40, "HEAD^{tree}": "c"*40}
        def git(*args):
            if args[0] == "merge-base":
                self.assertEqual(args, ("merge-base", "--is-ancestor", "b"*40, "a"*40))
                return ""
            return values[args[1]]
        self.assertEqual(identity(env, git), self.bound)
        def disconnected(*a):
            if a[0] == "merge-base":
                raise subprocess.CalledProcessError(1, a)
            return git(*a)
        self.assertIsNone(identity(env, disconnected)["tree"])
        states = ["success", "failure"] + ["skipped"]*(len(PHASES)-2)
        self.assertEqual(receipt(self.bound, states, {}, "failure")["reason"], "setup-failed")

    def test_timeouts_interruptions_and_skips_never_pass(self):
        for job, last, proof, reason in (
            ("cancelled", "cancelled", {}, "interrupted"),
            ("failure", "failure", {"reason": "interrupted"}, "interrupted"),
            ("failure", "failure", {"reason": "timeout"}, "timeout"),
            ("success", "skipped", {}, "browser-incomplete"),
        ):
            result = receipt(self.bound, self.good[:-1]+[last], proof, job)
            self.assertEqual(result["reason"], reason)
            self.assertNotIn("artifactSha256", result)
