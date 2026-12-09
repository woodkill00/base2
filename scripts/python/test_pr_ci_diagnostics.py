import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pr_ci_diagnostics as d

SHA = "a" * 40
REPO = "woodkill00/base2"
PR = {"number": 4, "head": {"sha": SHA, "ref": "topic", "repo": {"full_name": "other/base2"}}}


def run(**extra):
    return {"id": 10, "run_attempt": 2, "path": ".github/workflows/ci-e2e.yml",
            "head_sha": SHA, "head_branch": "topic", "head_repository": {"full_name": "other/base2"},
            "event": "pull_request", "status": "completed", "conclusion": "success",
            "pull_requests": [], **extra}


class DiagnosticsTest(unittest.TestCase):
    def test_only_exact_pr_and_fork(self):
        self.assertTrue(d.matches(run(), PR))
        self.assertFalse(d.matches(run(head_repository={"full_name": "intruder/base2"}), PR))
        self.assertFalse(d.matches(run(head_sha="b" * 40), PR))
        self.assertFalse(d.matches(run(pull_requests=[{"number": 3}]), PR))
        self.assertTrue(d.matches(run(pull_requests=[{"number": 4}], head_repository=None), PR))

    def test_failure_and_retry_are_separate(self):
        def api(_repo, path, _key=None):
            if "/artifacts" in path:
                return [{"id": 444, "expired": False}]
            retry = "/attempts/2/" in path
            return [{"id": 20 + retry, "name": "matrix / runner", "conclusion": "success" if retry else "timed_out",
                     "status": "completed", "steps": [
                         {"number": 1, "conclusion": "success"},
                         {"number": 2, "conclusion": "skipped" if retry else "cancelled"}]}]
        with patch.object(d, "api", side_effect=api):
            record = d.run_report(REPO, run(), all_attempts=True)
        first, last = record["attempts"]
        self.assertEqual(first["jobs"][0]["result"], "timed_out")
        self.assertEqual(first["jobs"][0]["steps"], [{"number": 2, "result": "cancelled"}])
        self.assertEqual(last["jobs"][0]["result"], "success")
        self.assertTrue(last["jobs"][0]["url"].endswith("/job/21"))
        self.assertEqual(record["artifact_scope"], "run, not attempt")

    def test_api_unavailable_is_not_green(self):
        with patch.object(d, "api", side_effect=d.EvidenceUnavailable):
            result = d.run_report(REPO, run(), all_attempts=False)
        self.assertTrue(result["evidence_incomplete"])
        self.assertIsNone(result["attempts"][0]["jobs"])
        self.assertIsNone(result["artifacts"])

    def test_pr_reports_missing_and_newest_run_and_archives_older(self):
        records = [run(id=9), run(id=11, status="in_progress", conclusion=None)]
        with patch.object(d, "api", side_effect=[PR, records, [PR], [], [], [], PR]):
            report = d.pr_report(REPO, 4)
        self.assertEqual(report["workflows"]["CI (e2e)"]["id"], 11)
        self.assertEqual(report["workflows"]["CI (e2e)"]["older_run_ids"], [9])
        self.assertEqual(report["workflows"]["CI (frontend)"]["state"], "not_observed")
        self.assertEqual(report["state"], "incomplete")

    def test_opt_in_pr_workflows_are_reported_only_when_run(self):
        opt_path, opt_name = next(iter(d.OPT_IN_PR_WORKFLOWS.items()))
        skipped = run(path=opt_path, conclusion="skipped", pull_requests=[{"number": 4}])
        with patch.object(d, "api", side_effect=[PR, [skipped], PR]):
            self.assertNotIn(opt_name, d.pr_report(REPO, 4)["workflows"])
        failed = run(path=opt_path, conclusion="failure", pull_requests=[{"number": 4}])
        with patch.object(d, "api", side_effect=[PR, [failed], [], [], [], PR]):
            self.assertEqual(d.pr_report(REPO, 4)["workflows"][opt_name]["state"], "failure")

    def test_metadata_is_not_echoed_into_public_report(self):
        bad = run(name="sensitive-value", head_branch="other-sensitive", conclusion="raw-secret")
        with patch.object(d, "api", side_effect=[[{"id": 20, "name": "secret job label", "status": "completed",
            "conclusion": "failure", "steps": [{"number": 2, "name": "secret step", "conclusion": "failure"}]}],
            [{"id": 42, "name": "secret artifact", "expired": True}]]):
            report = d.run_report(REPO, bad, all_attempts=False)
        out = d.render({"repository": REPO, "workflows": {"CI (e2e)": report}})
        self.assertNotIn("secret", out)
        self.assertIn("step 2: failure", out)
        self.assertIn("expired", out)

    def test_ambiguous_branch_runs_are_not_attributed(self):
        with patch.object(d, "api", side_effect=[PR, [run()], [PR, {**PR, "number": 5}], PR]):
            report = d.pr_report(REPO, 4)
        self.assertTrue(report["branch_association_unverified"])
        self.assertEqual(report["workflows"]["CI (e2e)"]["state"], "not_observed")

    def test_new_head_during_collection_marks_old_snapshot_stale(self):
        changed = {**PR, "head": {**PR["head"], "sha": "c" * 40}}
        with patch.object(d, "api", side_effect=[PR, [], changed]):
            report = d.pr_report(REPO, 4)
        self.assertEqual(report["pr_head_sha"], SHA)
        self.assertTrue(report["stale_head"])
        self.assertEqual(report["state"], "incomplete")

    def test_all_registered_workflows_and_partial_rerun(self):
        records = [{**run(), "id": i, "path": path, "pull_requests": [{"number": 4}]}
                   for i, path in enumerate(d.WORKFLOWS, 10)]

        def api(_repo, path, _key=None):
            if path == "pulls/4":
                return PR
            if path.startswith("actions/runs?"):
                return records
            if "/artifacts" in path:
                return []
            if "/attempts/1/" in path:
                return [{"id": 20, "conclusion": "success"},
                        {"id": 21, "conclusion": "failure"}]
            return [{"id": 22, "conclusion": "success"}]

        with patch.object(d, "api", side_effect=api):
            report = d.pr_report(REPO, 4)
        self.assertEqual(report["state"], "all_observed_workflows_succeeded")
        for workflow in report["workflows"].values():
            self.assertEqual(workflow["attempts"][0]["jobs"][1]["result"], "failure")
            self.assertEqual(len(workflow["attempts"][1]["jobs"]), 1)

    def test_pilot_required_only_for_its_same_repo_draft_into_main(self):
        pilot = {**PR, "draft": True, "base": {"ref": "main"},
                 "head": {**PR["head"], "ref": d.PILOT_BRANCH, "repo": {"full_name": REPO}}}
        for candidate, expected in (
            (pilot, True), (PR, False), ({**pilot, "draft": False}, False),
            ({**pilot, "base": {"ref": "release"}}, False),
            ({**pilot, "head": {**pilot["head"], "repo": {"full_name": "fork/base2"}}}, False),
        ):
            with self.subTest(expected=expected), patch.object(d, "api", side_effect=[candidate, [], candidate]):
                result = d.pr_report(REPO, 4)
                self.assertIs(result["pilot_required"], expected)
                self.assertEqual(d.PILOT_NAME in result["workflows"], expected)
                if expected:
                    self.assertEqual(result["workflows"][d.PILOT_NAME]["state"], "not_observed")
        with patch.object(d, "api", side_effect=[pilot, [], {**pilot, "draft": False}]):
            self.assertTrue(d.pr_report(REPO, 4)["stale_head"])

    def test_event_writes_only_safe_evidence(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder)
            event = target / "event.json"
            event.write_text(json.dumps({"repository": {"full_name": REPO},
                                         "workflow_run": run(conclusion="failure")}))
            output = target / "artifact"
            argv = ["cli", "--event", str(event), "--artifact-dir", str(output)]
            with (patch.object(d.sys, "argv", argv), patch.object(d.sys, "stdout"),
                  patch.object(d, "api", side_effect=[[{"id": 2, "conclusion": "failure",
                    "steps": [{"number": 4, "conclusion": "failure"}]}], []]) as api):
                self.assertEqual(d.main(), 0)
            self.assertIn("/attempts/2/", api.call_args_list[0].args[1])
            self.assertEqual(sorted(p.name for p in output.iterdir()), ["diagnostics.json", "summary.md"])
            self.assertIn("step 4: failure", (output / "summary.md").read_text())
            self.assertEqual(json.loads((output / "diagnostics.json").read_text())
                             ["workflows"]["CI (e2e)"]["state"], "failure")

    def test_registry_and_observer_cover_pr_triggers(self):
        root = Path(__file__).resolve().parents[2]
        discovered = {}
        for workflow in sorted((root / ".github/workflows").glob("*.y*ml")):
            source = workflow.read_text()
            # Repository convention: unquoted top-level on with block or flow events.
            event = re.search(r"^on:[ \t]*([^\n]*(?:\n[ \t]+[^\n]*)*)", source, flags=re.M)
            self.assertIsNotNone(event, f"Update diagnostics event inventory for {workflow.name}")
            first = event.group(0).splitlines()
            keys = [
                re.match(r"^  ([a-z_]+)\s*:", line) for line in first[1:]
            ]
            inline = first[0][3:].split("#", 1)[0].strip(" []").split(",")
            if "pull_request" in {m[1] for m in keys if m} or "pull_request" in {
                value.strip("' \"") for value in inline
            }:
                name = re.search(r"^name: (.*)$", source, flags=re.M)[1]
                discovered[workflow.relative_to(root).as_posix()] = name
        observer = (root / ".github/workflows/pr-ci-diagnostics.yml").read_text()
        watched = re.findall(r"^      - ([^\n]+)\n(?=      - |    types:)", observer, flags=re.M)
        self.assertEqual(discovered, d.PR_WORKFLOWS)
        self.assertEqual(watched, list(d.PR_WORKFLOWS.values()) + list(d.MANUAL_WORKFLOWS.values()))

    def test_requested_run_only_reads_requested_attempt(self):
        manual = run(path=".github/workflows/ci-load.yml", event="workflow_dispatch",
                     conclusion="failure")
        with patch.object(d, "api", side_effect=[
            manual, [{"id": 51, "conclusion": "failure", "steps": [
                {"number": 3, "conclusion": "failure"},
                {"number": 4, "conclusion": "skipped"}]}], []
        ]) as api:
            report = d.single_run_report(REPO, 10, 1)
        self.assertEqual(report["run_event"], "workflow_dispatch")
        self.assertIn("/attempts/1/", api.call_args_list[1].args[1])
        rendered = d.render(report)
        self.assertIn("/job/51#step:3:1", rendered)
        self.assertIn("step 4: skipped", rendered)
        self.assertIn("skipped steps", rendered)

    def test_run_rejects_unknown_workflow_future_attempt_or_mismatched_id(self):
        for record, attempt in [
            (run(path=".github/workflows/pr-ci-diagnostics.yml"), 1),
            (run(), 3), (run(id=11), 1),
        ]:
            with (self.subTest(record=record, attempt=attempt),
                  patch.object(d, "api", return_value=record), self.assertRaises(ValueError)):
                d.single_run_report(REPO, 10, attempt)

    def test_no_runner_and_no_artifact_is_explicitly_not_test_evidence(self):
        with patch.object(d, "api", side_effect=[run(conclusion="startup_failure", run_attempt=1), [], []]):
            report = d.single_run_report(REPO, 10)
        rendered = d.render(report)
        self.assertIn("No runner evidence", rendered)
        self.assertIn("configuration", rendered)
        self.assertIn("No uploaded artifacts", rendered)
        self.assertTrue(report["workflows"]["CI (e2e)"]["evidence_incomplete"])

    def test_no_claim_of_current_workflow_status_for_a_prior_attempt(self):
        with patch.object(d, "api", side_effect=[run(), [
            {"id": 51, "conclusion": "failure"}
        ], []]):
            source = d.single_run_report(REPO, 10, 1)["workflows"]["CI (e2e)"]
        self.assertEqual(source["state"], "historical_attempt")
        self.assertEqual(source["attempts"][0]["jobs"][0]["result"], "failure")

    def test_bash_entrypoint_preserves_first_failure_after_corrected_push(self):
        root = Path(__file__).resolve().parents[2]
        with tempfile.TemporaryDirectory() as folder:
            temp = Path(folder)
            old = run(id=10, run_attempt=1, conclusion="failure", status="completed")
            new = run(id=11, run_attempt=1, head_sha="b" * 40)
            records = {
                "actions/runs/10": old, "actions/runs/11": new,
                "actions/runs/10/attempts/1/jobs?per_page=100": {"jobs": [
                    {"id": 20, "conclusion": "failure", "steps": [
                        {"number": 4, "conclusion": "failure"},
                        {"number": 5, "conclusion": "skipped"},
                        {"number": 8, "conclusion": "failure"},
                    ]}, {"id": 21, "conclusion": "cancelled"}]},
                "actions/runs/11/attempts/1/jobs?per_page=100": {"jobs": [
                    {"id": 22, "conclusion": "success"},
                    {"id": 23, "conclusion": "success"}]},
                "actions/runs/10/artifacts?per_page=100": {"artifacts": [
                    {"id": 30, "expired": False}]},
                "actions/runs/11/artifacts?per_page=100": {"artifacts": []},
            }
            (temp / "fixture.json").write_text(json.dumps(records))
            gh = temp / "gh"
            gh.write_text(
                f"#!{sys.executable}\n"
                "import json, sys\n"
                "from pathlib import Path\n"
                "assert sys.argv[1] == 'api', 'collector must never mutate runs'\n"
                "records = json.loads(Path(__file__).with_name('fixture.json').read_text())\n"
                f"print(json.dumps(records[sys.argv[-1].removeprefix('repos/{REPO}/')]))\n"
            )
            gh.chmod(0o755)

            def collect(run_id):
                return subprocess.run(
                    ["bash", str(root / "scripts/bash/pr-ci-diagnostics.sh"),
                     "--run", str(run_id), "--attempt", "1"],
                    cwd=root, env={**os.environ, "PATH": f"{temp}:{os.environ['PATH']}"},
                    text=True, check=True, capture_output=True,
                ).stdout

            original = collect(10)
            for detail in ("step 4: failure", "step 8: failure", "step 5: skipped",
                           "cancelled", "Artifact 30"):
                self.assertIn(detail, original)
            self.assertIn("CI (e2e): success", collect(11))
            self.assertEqual(collect(10), original)

    def test_gh_pagination(self):
        with patch.object(d.subprocess, "run") as proc:
            proc.return_value.returncode = 0
            proc.return_value.stdout = '{"jobs":[{"id":1}]}\n{"jobs":[{"id":2}]}'
            self.assertEqual(d.api(REPO, "jobs?per_page=100", "jobs"), [{"id": 1}, {"id": 2}])
            self.assertIn("--paginate", proc.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
