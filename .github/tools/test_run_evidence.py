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
