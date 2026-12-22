"""Offline command wrapper and upload regressions."""
import json
import os
from pathlib import Path
import shlex
import signal
import subprocess
import sys
import time
import unittest
from tempfile import TemporaryDirectory

import yaml

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / ".github/tools/run_evidence.py"


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.cmd = [sys.executable, "-B", str(SCRIPT), "--lane", "backend", "--output", str(self.folder)]

    def finish(self, outcomes, status="failure"):
        subprocess.run([*self.cmd, "--finalize", "--status", status, "--outcomes", outcomes], check=True)
        return json.loads((self.folder/"summary.json").read_text())

    def test_failure_privacy_and_first_error(self):
        result = subprocess.run([*self.cmd, "--", sys.executable, "-c",
            "print('AssertionError token=do-not-emit'); print('SyntaxError'); raise SystemExit(21)"],
            capture_output=True)
        self.assertEqual((result.returncode,result.stderr),(21,b""))
        self.assertNotIn(b"do-not-emit",result.stdout)
        self.assertIn("followUp",json.loads(result.stdout))
        self.assertEqual(subprocess.call([*self.cmd,"--step","2","--","false"]),1)
        doc = self.finish("failure,failure,skipped")
        self.assertEqual(doc["firstFailedStep"],1)
        self.assertEqual(doc["steps"][0]["firstError"],"assertion")
        self.assertEqual(doc["steps"][0]["returnCode"],21)
        self.assertFalse(doc["missing"])
        for path in self.folder.iterdir():
            self.assertNotIn("do-not-emit",path.read_text())

    def test_timeout(self):
        self.assertEqual(subprocess.call([*self.cmd,"--timeout","1","--","sleep","5"]),124)
        row = self.finish("failure")["steps"][0]
        self.assertEqual(row["result"],"timed_out")
        self.assertTrue(row["truncated"])

    def test_signal_and_missing(self):
        with subprocess.Popen([*self.cmd,"--","sleep","8"]) as proc:
            for _ in range(100):
                if (self.folder/"step-1.json").exists():
                    break
                time.sleep(.02)
            proc.send_signal(signal.SIGTERM)
            self.assertEqual(proc.wait(timeout=4),143)
        doc = self.finish("cancelled,", "cancelled")
        self.assertTrue(doc["missing"])
        self.assertEqual(doc["steps"][0]["result"],"cancelled")

    def test_bounded_and_malformed(self):
        self.assertEqual(subprocess.call([*self.cmd,"--",sys.executable,"-c","print('x'*2000000)"]),0)
        (self.folder/"step-2.json").write_text('{"extra":"private"}')
        doc = self.finish("success,failure")
        self.assertTrue(doc["truncated"] and doc["missing"])
        self.assertNotIn("private",json.dumps(doc))

    def test_visual_signal_survives_truncated_windows(self):
        cmd = [*self.cmd, "--lane", "visual", "--", sys.executable, "-c",
               "print('x'*1200000); print('invalid-reference-set private-value'); print('x'*1200000); exit(1)"]
        result = subprocess.run(cmd, capture_output=True)
        self.assertEqual(result.returncode, 1)
        self.assertNotIn(b"private-value", result.stdout)
        self.assertIn(b"invalid-reference-set",result.stdout)
        row = self.finish("failure")["steps"][0]
        self.assertEqual(row["firstError"],"snapshot")
        self.assertEqual(row["visualSignal"],"invalid-reference-set")
        self.assertTrue(row["truncated"])

    def test_build_diagnostics(self):
        result = subprocess.run([*self.cmd,"--","/usr/bin/bash","-e","-c",
            "echo 'private.ts error TS2322: unsafe'; echo '12 passed, 4 failed'; exit 2"],
            capture_output=True)
        self.assertEqual(result.returncode,2)
        row = self.finish("failure")["steps"][0]
        self.assertEqual(row["typescript"],"TS2322")
        self.assertEqual(row["testCounts"],{"passed":12,"failed":4})
        self.assertNotIn("unsafe",json.dumps(row))
        self.assertNotIn("private.ts",json.dumps(row))

    def test_evidence_write_failure_never_skips_or_masks_child(self):
        bad = self.folder/"blocked"
        bad.write_text("file")
        for code in (0, 27):
            result = subprocess.run([*self.cmd,"--output",str(bad),"--","/usr/bin/bash","-e","-c",
                                     f"echo ran > executed; exit {code}"],cwd=self.folder,capture_output=True)
            self.assertEqual(result.returncode,code)
            self.assertEqual((self.folder/"executed").read_text(),"ran\n")
            self.assertEqual(json.loads(result.stdout),dict(step=1,returnCode=code,missing=True))

    def test_result_projection_failure_preserves_child(self):
        from unittest.mock import patch
        import run_evidence as runner
        with patch.object(runner, "details", side_effect=ValueError):
            for index, code in enumerate((0, 27),1):
                self.assertEqual(runner.execute(self.folder,index,["bash","-c",f"exit {code}"],3,"backend"),code)
        self.assertTrue(self.finish("success,failure")["missing"])

    def test_outcomes_only(self):
        self.cmd[self.cmd.index("backend")] = "security"
        summary = self.finish("success,failure,skipped")
        self.assertEqual(summary["evidenceMode"],"outcome_only")
        self.assertIsNone(summary["steps"][1]["returnCode"])
        self.assertFalse(summary["missing"])
        self.assertEqual(summary["firstFailedStep"],2)
        self.assertTrue(self.finish("success,,failure")["missing"])

    def test_workflow_contract(self):
        seen = 0
        for lane in ("backend","frontend","visual-review"):
            doc = yaml.safe_load((ROOT/".github/workflows"/f"ci-{lane}.yml").read_text())
            for job in doc["jobs"].values():
                wrapped = [s for s in job["steps"] if "run_evidence.py" in s.get("shell","")]
                if not wrapped:
                    continue
                seen += 1
                self.assertTrue(any(s.get("uses","").startswith("actions/checkout@")
                                    and not s.get("with",{}).get("sparse-checkout")
                                    for s in job["steps"][:job["steps"].index(wrapped[0])]))
                self.assertTrue(SCRIPT.is_file())
                finalize, = [s for s in job["steps"] if s.get("id")=="command_summary"]
                upload, = [s for s in job["steps"] if s.get("name")=="Retain bounded command evidence"]
                self.assertIn("always()",finalize["if"])
                self.assertIn("always()",upload["if"])
                self.assertEqual(upload["with"]["path"],"${{ runner.temp }}/base2-run/summary.json")
                for index, step in enumerate(wrapped,1):
                    self.assertIn(f"--step {index} --",step["shell"])
                    self.assertIn("steps."+step["id"]+".outcome",finalize["run"])
                    self.assertEqual("pipefail" in step["shell"],
                                     lane=="visual-review" or step["id"]=="operations_hc_acceptance")
                    script = self.folder/"test.sh"
                    script.write_text("false | true\n")
                    location = self.folder / str(seen)
                    location.mkdir(exist_ok=True)
                    shell = step["shell"]
                    self.assertNotIn("${{",shell)
                    argv = shlex.split(shell.format(script))
                    defaults = job.get("defaults",{}).get("run",{})
                    wd = ROOT / step.get("working-directory",defaults.get("working-directory","."))
                    self.assertEqual((wd / argv[1]).resolve(),SCRIPT)
                    result = subprocess.run(argv,cwd=wd,env=dict(os.environ,RUNNER_TEMP=str(location)),
                                            capture_output=True)
                    self.assertEqual(result.returncode, int("pipefail" in shell))
                    self.assertTrue((location/"base2-run"/f"step-{index}.json").is_file())
        self.assertEqual(seen,5)


class BackendDiagnosticTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.repo = self.root/"repo"
        self.folder = self.root/"receipts"
        self.wrapper = self.repo/".github/tools/run_evidence.py"
        self.wrapper.parent.mkdir(parents=True)
        self.wrapper.write_bytes(SCRIPT.read_bytes())
        for path in ("api/known_one.py", "api/known_two.py", "api/known_three.py",
                     "django/known_four.py", "scripts/other.py", "api/not_file.py/child.py"):
            target = self.repo/path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("# synthetic tracked path only\n")
        (self.repo/"api/link.py").symlink_to("known_one.py")
        self.git("init", "-q")
        self.git("add", ".")
        self.git("-c", "user.name=Synthetic", "-c", "user.email=fixture@example.invalid",
                 "-c", "core.hooksPath=/dev/null", "commit", "-qm", "fixture")
        (self.repo/"api/untracked_secret.py").write_text("# intentionally not in HEAD\n")
        (self.repo/"api/staged_secret.py").write_text("# intentionally staged but not in HEAD\n")
        self.git("add", "api/staged_secret.py")

    def git(self, *args):
        subprocess.run(["git", *args], cwd=self.repo, check=True, capture_output=True,
                       env={"PATH": os.defpath, "LC_ALL": "C", "GIT_CONFIG_NOSYSTEM": "1",
                            "GIT_CONFIG_GLOBAL": "/dev/null"})

    def check_output(self, payload, *, step=1, lane="backend", code=1, source=None, wrapper=None):
        script = source or (
            "import sys; sys.stdout.buffer.write(" + repr(payload) +
            "); sys.stdout.buffer.flush(); raise SystemExit(" + str(code) + ")"
        )
        result = subprocess.run([sys.executable, "-B", str(wrapper or self.wrapper),
                                 "--lane", lane, "--step", str(step), "--output", str(self.folder),
                                 "--", sys.executable, "-c", script],
                                cwd=self.repo, capture_output=True)
        self.assertEqual(result.returncode, code, result.stdout)
        self.assertEqual(result.stderr, b"")
        row = json.loads(result.stdout.splitlines()[-1])
        self.assertEqual(json.loads((self.folder/f"step-{step}.json").read_text())["returnCode"], code)
        return row, result.stdout

    def finish(self, outcomes, lane="backend"):
        subprocess.run([sys.executable, "-B", str(self.wrapper), "--lane", lane,
                        "--output", str(self.folder), "--finalize", "--status", "failure",
                        "--outcomes", outcomes], cwd=self.repo, check=True, capture_output=True)
        return json.loads((self.folder/"summary.json").read_text())

    def test_ruff_projects_at_most_three_distinct_regular_head_paths(self):
        row, stdout = self.check_output(
            b"/home/private/api/known_one.py:1:2: F821 absolute-secret\n"
            b"api/../api/known_one.py:1:2: F821 traversal-secret\n"
            b"scripts/other.py:1:2: F821 outside-service-secret\n"
            b"api/untracked_secret.py:1:2: F821 untracked\n"
            b"api/staged_secret.py:1:2: F821 uncommitted\n"
            b"api/link.py:1:2: F821 symlink\n"
            b"api/not_file.py:1:2: F821 directory\n"
            b"api/known_one.py:1:2: KEY999 arbitrary-code-secret\n"
            b"api/known_one.py:12:8: F821 [*] token=private-secret\n"
            b"api/known_one.py:12:8: F821 different secret message\n"
            b"\x1b[1mapi/known_two.py\x1b[0m:2:3: E722 sensitive text\n"
            b"api/known_three.py:4:5: B006 arbitrary contents\n"
            b"django/known_four.py:6:1: C901 fourth distinct observation\n",
            code=21,
        )
        expected = [
            {"path": "api/known_one.py", "line": 12, "column": 8, "code": "F821"},
            {"path": "api/known_two.py", "line": 2, "column": 3, "code": "E722"},
            {"path": "api/known_three.py", "line": 4, "column": 5, "code": "B006"},
        ]
        self.assertEqual(row["backendDiagnostics"], expected)
        doc = self.finish("failure")
        self.assertEqual(doc["steps"][0]["backendDiagnostics"], expected)
        self.assertEqual(doc["firstFailedStep"], 1)
        for private in ("absolute-secret", "traversal-secret", "outside-service-secret",
                        "untracked_secret", "staged_secret", "private-secret", "/home/private",
                        "KEY999", "fourth distinct", "django/known_four.py", "scripts/other.py"):
            self.assertNotIn(private.encode(), stdout)
            self.assertNotIn(private, json.dumps(doc))

    def test_mypy_only_known_codes_and_error_lines(self):
        row, stdout = self.check_output(
            b"api/known_one.py:15:0: error: token=private-mypy-message  [assignment]\n"
            b"api/known_one.py:20: note: debug-sensitive  [arg-type]\n"
            b"api/known_two.py:22:3: error: value  [unknown-private-token]\n"
            b"api/known_two.py:22:3: error: value  [arg-type] trailing-private\n"
            b"api/known_three.py:4: error: no-column-message  [return-value]\n",
            step=5, code=1,
        )
        expected = [
            {"path": "api/known_one.py", "line": 15, "column": 0, "code": "assignment"},
            {"path": "api/known_three.py", "line": 4, "column": None, "code": "return-value"},
        ]
        self.assertEqual(row["backendDiagnostics"], expected)
        doc = self.finish("skipped,skipped,skipped,skipped,failure")
        self.assertEqual(doc["steps"][4]["backendDiagnostics"], expected)
        for private in (b"private-mypy-message", b"debug-sensitive", b"unknown-private-token",
                        b"trailing-private", b"no-column-message", b"api/known_two.py"):
            self.assertNotIn(private, stdout)
            self.assertNotIn(private.decode(), json.dumps(doc))

    def test_complete_streaming_lines_survive_only_real_truncation(self):
        source = (
            "import sys; out=sys.stdout.buffer;"
            "out.write(b'x'*1200000);"
            "out.write(b'api/known_one.py:1:2: F821 false-suffix-secret\n');"
            "out.write(b'api/known_two.py:7:9: F821 real-secret-message\n');"
            "out.write(b'api/known_three.py:1:1: F821 incomplete-secret');"
            "out.flush();raise SystemExit(17)"
        )
        # Keep newline escapes in the child source, not literal embedded newlines.
        source = source.replace("\n", "\\n")
        row, stdout = self.check_output(b"", source=source, code=17)
        self.assertTrue(row["truncated"])
        self.assertEqual(row["backendDiagnostics"],
                         [{"path": "api/known_two.py", "line": 7, "column": 9, "code": "F821"}])
        doc = self.finish("failure")
        self.assertTrue(doc["truncated"])
        self.assertEqual(doc["steps"][0]["backendDiagnostics"], row["backendDiagnostics"])
        self.assertNotIn(b"secret", stdout)
        self.assertNotIn("secret", json.dumps(doc))

    def test_success_and_other_backend_steps_and_lanes_keep_old_shape(self):
        payload = b"api/known_one.py:12:8: F821 secret-text\n"
        for step, lane, code in ((1, "backend", 0), (2, "backend", 9),
                                  (3, "frontend", 9), (4, "integration", 9)):
            with self.subTest(step=step, lane=lane, code=code):
                row, stdout = self.check_output(payload, step=step, lane=lane, code=code)
                self.assertNotIn("backendDiagnostics", row)
                self.assertNotIn(b"secret-text", stdout)

    def test_finalize_revalidates_tracked_paths_and_rejects_malformed_records(self):
        row, _ = self.check_output(b"api/known_one.py:1:2: F821 ignored-text\n")
        filename = self.folder/"step-1.json"
        raw = json.loads(filename.read_text())
        self.assertEqual(row["backendDiagnostics"], raw["backendDiagnostics"])
        for mutation in (
            lambda d: d["backendDiagnostics"][0].update(path="/home/private/tracked.py"),
            lambda d: d["backendDiagnostics"][0].update(path="api/untracked_secret.py"),
            lambda d: d["backendDiagnostics"][0].update(path="api/staged_secret.py"),
            lambda d: d["backendDiagnostics"][0].update(path="api/link.py"),
            lambda d: d["backendDiagnostics"][0].update(path="api/../api/known_one.py"),
            lambda d: d["backendDiagnostics"][0].update(line=True),
            lambda d: d["backendDiagnostics"][0].update(column=0),
            lambda d: d["backendDiagnostics"][0].update(code="assignment"),
            lambda d: d["backendDiagnostics"][0].update(code="KEY999"),
            lambda d: d["backendDiagnostics"][0].update(message="secret-private-message"),
            lambda d: d["backendDiagnostics"].extend(d["backendDiagnostics"]*3),
            lambda d: d["backendDiagnostics"].extend(d["backendDiagnostics"]),
            lambda d: d.update(result="success", returnCode=0),
        ):
            import copy
            data = copy.deepcopy(raw)
            mutation(data)
            filename.write_text(json.dumps(data))
            summary = self.finish("failure")
            self.assertTrue(summary["missing"])
            self.assertNotIn("backendDiagnostics", summary["steps"][0])
            self.assertNotIn("secret-private-message", json.dumps(summary))
        # Duplicate JSON fields and oversize receipts are also fail-closed.
        filename.write_text(json.dumps(raw).replace('"line": 1', '"line": 2, "line": 1'))
        self.assertTrue(self.finish("failure")["missing"])
        filename.write_text(json.dumps(raw) + " "*2200)
        self.assertTrue(self.finish("failure")["missing"])
        filename.write_text(json.dumps(raw))
        wrong_lane = self.finish("failure", lane="visual")
        self.assertTrue(wrong_lane["missing"])
        self.assertNotIn("backendDiagnostics", wrong_lane["steps"][0])

    def test_tracking_failure_cannot_change_child_exit(self):
        isolated = self.root/"not-a-repo"/".github/tools/run_evidence.py"
        isolated.parent.mkdir(parents=True)
        isolated.write_bytes(SCRIPT.read_bytes())
        row, stdout = self.check_output(b"api/known_one.py:1:2: F821 secret-text\n",
                                        code=28, wrapper=isolated)
        self.assertEqual(row["returnCode"], 28)
        self.assertNotIn("backendDiagnostics", row)
        self.assertNotIn(b"secret-text", stdout)

    def test_backend_workflow_requests_stable_format_without_changing_tools(self):
        doc = yaml.safe_load((ROOT/".github/workflows/ci-backend.yml").read_text())
        steps = [step for job in doc["jobs"].values() for step in job["steps"]]
        ruff, = [step for step in steps if step.get("name") == "Ruff (lint)"]
        mypy, = [step for step in steps if step.get("name") == "Mypy (typecheck)"]
        self.assertIn("--output-format concise", ruff["run"])
        for flag in ("--show-column-numbers", "--show-error-codes", "--no-pretty", "--no-color-output"):
            self.assertEqual(mypy["run"].count(flag), 2)
        self.assertIn("--exclude '.*/migrations/.*' django", mypy["run"])
        recovery, = [step for step in steps if step.get("name") == "Recovery security and disposable harness contracts"]
        self.assertNotIn("--output-format", recovery["run"])
        self.assertNotIn("--show-column-numbers", recovery["run"])
