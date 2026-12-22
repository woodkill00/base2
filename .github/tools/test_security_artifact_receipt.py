"""Receipt and workflow fail-closed regressions; no provider or network needed."""
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest

from security_artifact_receipt import fingerprint, verify, MAX_BYTES

ROOT = Path(__file__).resolve().parents[2]
ACTION = "actions/upload-artifact@b7c566a772e6b6bfb58ed0dc250532a479d7789f"


class SecurityArtifactTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        (self.folder / "summary.json").write_text('{"status":"failure"}')
        self.env = {"INPUT_HASH": fingerprint(self.folder, False), "FIRST_OUTCOME": "success",
                    "FIRST_ID": "123", "FIRST_DIGEST": "a"*64, "RETRY_OUTCOME": "skipped"}

    def test_primary_and_policy_failure_remain_separate(self):
        result = verify(self.folder, False, self.env)
        self.assertEqual((result["transport"], result["artifactId"]), ("primary", 123))
        self.assertEqual(json.loads((self.folder/"summary.json").read_text())["status"], "failure")

    def test_failed_primary_with_valid_retry(self):
        env = dict(self.env, FIRST_OUTCOME="failure", RETRY_OUTCOME="success",
                   RETRY_ID="456", RETRY_DIGEST="b"*64)
        self.assertEqual(verify(self.folder, False, env)["artifactId"], 456)

    def test_no_valid_upload_never_passes(self):
        for outcome in ("failure", "cancelled", "skipped", "timed_out", ""):
            with self.subTest(outcome=outcome), self.assertRaises(ValueError):
                verify(self.folder, False, dict(self.env,FIRST_OUTCOME=outcome))
        for key, value in (("FIRST_ID","0"),("FIRST_ID","1e4"),("FIRST_DIGEST",""),
                           ("FIRST_DIGEST","xyz"),("FIRST_DIGEST","a"*63)):
            with self.subTest(key=key,value=value), self.assertRaises(ValueError):
                verify(self.folder,False,dict(self.env,**{key:value}))

    def test_unnecessary_second_upload_fails(self):
        with self.assertRaises(ValueError):
            verify(self.folder,False,dict(self.env,RETRY_OUTCOME="success",RETRY_ID="7",RETRY_DIGEST="b"*64))

    def test_missing_or_changed_input(self):
        for bad in ("", "b"*64, "not-a-hash"):
            with self.assertRaises(ValueError):
                verify(self.folder,False,dict(self.env,INPUT_HASH=bad))
        (self.folder/"summary.json").write_text('{"status":"success"}')
        with self.assertRaises(ValueError):
            verify(self.folder,False,self.env)
        (self.folder/"summary.json").unlink()
        with self.assertRaises(OSError):
            verify(self.folder,False,self.env)

    def test_scanner_required_where_declared(self):
        with self.assertRaises(OSError):
            fingerprint(self.folder,True)
        (self.folder/"scanner.json").write_text('{"findings":[]}')
        self.assertNotEqual(fingerprint(self.folder,False),fingerprint(self.folder,True))
        env=dict(self.env,INPUT_HASH=fingerprint(self.folder,True))
        self.assertEqual(verify(self.folder,True,env)["transport"],"primary")
        (self.folder/"scanner.json").write_text('{"findings":[1]}')
        with self.assertRaises(ValueError):
            verify(self.folder,True,env)

    def test_invalid_inputs_are_refused(self):
        path=self.folder/"summary.json"
        path.unlink()
        path.symlink_to("/etc/passwd")
        with self.assertRaises(OSError):
            fingerprint(self.folder,False)
        path.unlink()
        for raw in (b"", b"[]", b"not json", b"x"*(MAX_BYTES+1)):
            path.write_bytes(raw)
            with self.assertRaises(ValueError):
                fingerprint(self.folder,False)

    def test_all_security_jobs_preserve_mandatory_upload(self):
        src=(ROOT/".github/workflows/security.yml").read_text()
        jobs=re.split(r"(?m)^  ([a-z][a-z0-9-]*):\n    runs-on:",src)[1:]
        self.assertEqual(len(jobs),16)
        for name,body in zip(jobs[::2],jobs[1::2]):
            with self.subTest(job=name):
                capture,upload,retry,require,receipt=[body.index(x) for x in (
                    "name: Bind supplemental security evidence inputs",
                    "name: Retain supplemental security evidence",
                    "name: Retry supplemental security evidence transport once",
                    "name: Require retained supplemental security evidence",
                    "name: Write job evidence receipt")]
                self.assertEqual(sorted([capture,upload,retry,require,receipt]),[capture,upload,retry,require,receipt])
                a,b,c=body[upload:retry],body[retry:require],body[require:receipt]
                for step in (a,b):
                    self.assertIn(ACTION,step)
                    self.assertIn("continue-on-error: true",step)
                    self.assertIn("timeout-minutes: 4",step)
                    self.assertIn("if-no-files-found: error",step)
                    self.assertIn("retention-days: 7",step)
                    self.assertNotIn("overwrite:",step)
                    self.assertIn("steps.security-evidence-inputs.outcome == 'success'",step)
                    self.assertIn("/security-evidence/summary.json",step)
                self.assertIn("steps.security-evidence-upload.outcome != 'success'",b)
                self.assertIn("github.run_attempt }}-retry",b)
                self.assertIn("always()",body[capture:upload])
                self.assertNotIn("!cancelled()",body[capture:upload])
                self.assertNotIn("!cancelled()",a)
                self.assertIn("!cancelled()",b)
                self.assertIn("always() && !cancelled()",c)
                self.assertNotIn("continue-on-error",c)
                self.assertIn("security_artifact_receipt.py verify",c)
                self.assertIn("outputs.artifact-id",c)
                self.assertIn("outputs.artifact-digest",c)
                has_scanner=name in ("pip-audit","sbom-scan")
                for step in (a,b):
                    self.assertEqual("scanner.json" in step,has_scanner)
                self.assertEqual("verify --scanner" in c,has_scanner)


if __name__ == "__main__":
    unittest.main()
