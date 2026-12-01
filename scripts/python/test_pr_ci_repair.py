import contextlib
import io
import hashlib
import pathlib
import sys
import tempfile
import unittest
from unittest.mock import patch

import pr_ci_repair as r

OLD, NEW = "a" * 40, "b" * 40
BRANCH = "125-pr-failure-diagnostics"
LOG = "e2e\tInstall Playwright browser\t2026-11-30T18:58:52Z Error: ERROR: Playwright does not support chromium on ubuntu26.04-x64\n"


LOCK, PACKAGE = b'fixture lock', b'fixture package'


def source():
    return b'name: E2E test fixture\njobs:\n  e2e:\n' + r.RUNNER_LINE


def report(state="non_green"):
    return {"state": state, "pr_head_sha": OLD, "stale_head": False, "workflows": {
        n: {"state": "success"} for n in r.WORKFLOWS.values()
    }}


class RepairTest(unittest.TestCase):
    def setUp(self):
        fixtures = patch.multiple(r, WORKFLOW_DIGEST=hashlib.sha256(source()).hexdigest(),
                                  LOCK_DIGEST=hashlib.sha256(LOCK).hexdigest(),
                                  PACKAGE_DIGEST=hashlib.sha256(PACKAGE).hexdigest())
        fixtures.start()
        self.addCleanup(fixtures.stop)

    def test_recipe_only_changes_one_line_with_matching_inputs(self):
        data, lock, package = source(), LOCK, PACKAGE
        new = r.recipe(data, lock, package, LOG)
        self.assertEqual(new, data.replace(r.RUNNER_LINE, b"    runs-on: ubuntu-24.04\n"))
        for args in [(data, lock, package, "unknown"), (data, lock + b" ", package, LOG),
                     (data, lock, package + b" ", LOG), (data + b" ", lock, package, LOG),
                     (new, lock, package, LOG)]:
            self.assertIsNone(r.recipe(*args))

    def test_only_open_same_repo_feature_draft(self):
        ref = {"sha": OLD, "ref": BRANCH, "repo": {"full_name": r.REPO}}
        base = {**ref, "ref": "main"}
        data = {"number": 91, "draft": True, "state": "open", "base": base, "head": ref}
        with patch.object(r, "api", return_value=data):
            self.assertEqual(r.draft(91), (BRANCH, OLD))
        for mutation in [{"draft": False}, {"state": "closed"},
                         {"head": {**ref, "repo": {"full_name": "fork/base2"}}},
                         {"head": {**ref, "ref": "main"}}, {"base": {**base, "ref": "release"}}]:
            with patch.object(r, "api", return_value={**data, **mutation}):
                with self.assertRaises(r.StopRepair):
                    r.draft(91)

    def test_only_selects_recipe_for_matching_failed_phase(self):
        candidate = report()
        candidate["workflows"][r.E2E].update(state="failure", id=456)
        job = {"id": 23, "name": "e2e", "conclusion": "failure",
               "steps": [{"name": "Install Playwright browser", "conclusion": "failure", "number": 5}]}
        with (patch.object(r, "jobs_for", return_value=[job]),
              patch.object(r, "checked", return_value=LOG) as checked):
            evidence, repair = r.collect_failed_jobs(candidate)
            self.assertEqual(repair, (23, LOG))
            self.assertEqual(evidence[0]["failed_steps"], [5])
            self.assertNotIn(LOG, str(evidence))
            checked.assert_called_once_with("gh", "run", "view", "--repo", r.REPO,
                                            "--job", "23", "--log-failed")
        job["steps"][0]["name"] = "Run Playwright"
        with patch.object(r, "jobs_for", return_value=[job]), patch.object(r, "checked", return_value=LOG):
            self.assertIsNone(r.collect_failed_jobs(candidate)[1])

    def test_success_needs_actual_required_steps(self):
        candidate = report("all_observed_workflows_succeeded")
        ids = {}
        for name in r.EXPECTED_STEPS:
            wf = candidate["workflows"][name]
            wf["name"] = name
            ids[name] = [{"name": job, "conclusion": "success", "steps": [
                {"name": step, "conclusion": "success"} for step in steps]}
                for job, steps in r.EXPECTED_STEPS[name].items()]
        self.assertEqual(set(r.EXPECTED_STEPS), set(r.WORKFLOWS.values()))
        with patch.object(r, "jobs_for", side_effect=lambda w: ids[w["name"]]):
            self.assertEqual(r.verify_once(candidate, OLD), "passed")
            self.assertEqual(r.verify_once(candidate, NEW), "head_changed")
            ids[r.PILOT_NAME][0]["steps"][0]["conclusion"] = "skipped"
            self.assertEqual(r.verify_once(candidate, OLD), "passed")
            candidate["pilot_required"] = True
            self.assertEqual(r.verify_once(candidate, OLD), "required_step_not_verified")
            ids[r.PILOT_NAME][0]["steps"][0]["conclusion"] = "success"
            ids[r.E2E][0]["steps"][0]["conclusion"] = "skipped"
            self.assertEqual(r.verify_once(candidate, OLD), "required_step_not_verified")

    def test_no_workflow_rerun_and_bounded_verification(self):
        with (patch.object(r, "draft", return_value=(BRANCH, NEW)),
              patch.object(r, "terminal_inventory", return_value=False),
              patch.object(r, "pr_report") as collect, patch.object(r.time, "sleep") as sleep):
            self.assertEqual(r.wait_for_new_head(91, NEW, 0), "pending")
            collect.assert_not_called()
            sleep.assert_not_called()

    def test_cli_dry_run_then_single_push_checks_new_commit(self):
        with tempfile.TemporaryDirectory() as temp:
            root = pathlib.Path(temp)
            for path, data in [(r.E2E_PATH, source()), (r.LOCK_PATH, LOCK),
                               (r.PACKAGE_PATH, PACKAGE)]:
                file = root / path
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_bytes(data)
            def fake_git(_root, *args):
                if args == ("rev-parse", "HEAD"):
                    return NEW + "\n"
                if args == ("diff", "--no-ext-diff", "--name-only"):
                    return r.E2E_PATH + "\n"
                return ""
            with (patch.object(r, "__file__", str(root / "scripts/python/pr_ci_repair.py")),
                  patch.object(r, "draft", return_value=(BRANCH, OLD)),
                  patch.object(r, "pr_report", return_value=report()),
                  patch.object(r, "collect_failed_jobs", return_value=([], (23, LOG))),
                  patch.object(r, "clean_exact") as clean,
                  patch.object(r, "run_git", side_effect=fake_git) as git,
                  patch.object(r, "wait_for_new_head", return_value="not_green") as wait,
                  contextlib.redirect_stdout(io.StringIO())):
                with patch.object(sys, "argv", ["repair", "--pr", "91"]):
                    self.assertEqual(r.main(), 0)
                self.assertEqual((root / r.E2E_PATH).read_bytes(), source())
                git.assert_not_called()
                with patch.object(sys, "argv", ["repair", "--pr", "91", "--apply", "--wait-seconds", "0"]):
                    self.assertEqual(r.main(), 2)
                clean.assert_called_once_with(root, BRANCH, OLD)
                pushes = [c.args[1:] for c in git.call_args_list if c.args[1] == "push"]
                self.assertEqual(pushes, [("push", "origin", f"{NEW}:refs/heads/{BRANCH}")])
                wait.assert_called_once_with(91, NEW, 0)
                self.assertEqual((root / r.E2E_PATH).read_bytes(),
                                 source().replace(r.RUNNER_LINE, b"    runs-on: ubuntu-24.04\n"))

    def test_stale_report_cannot_even_open_failure_logs(self):
        candidate = {**report(), "stale_head": True}
        with (patch.object(sys, "argv", ["repair", "--pr", "91", "--apply"]),
              patch.object(r, "draft", return_value=(BRANCH, OLD)),
              patch.object(r, "pr_report", return_value=candidate),
              patch.object(r, "collect_failed_jobs") as identify, patch.object(r, "run_git") as git,
              contextlib.redirect_stderr(io.StringIO())):
            self.assertEqual(r.main(), 2)
            identify.assert_not_called()
            git.assert_not_called()


if __name__ == "__main__":
    unittest.main()
