import json, subprocess, sys, tempfile, unittest
from pathlib import Path

TOOL = Path(__file__).with_name("adjacent-journeys-report.py")

class Contract(unittest.TestCase):
    def test_supported_and_loss_modes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            p = root / ".artifacts/adjacent-native-chromium/99-2/journeys/results.private.json"
            p.parent.mkdir(parents=True)
            def run(code="1", attempt="2"):
                return json.loads(subprocess.check_output([sys.executable,str(TOOL),tmp,"99",attempt,code]))
            self.assertEqual(run()["category"], "missing-report")
            self.assertEqual(run("124")["category"], "missing-report")
            p.write_bytes(b"")
            self.assertEqual(run()["category"], "empty-report")
            p.write_text("null")
            self.assertEqual(run()["category"], "unusable-report")
            p.write_text("{")
            self.assertEqual(run()["category"], "unusable-report")
            p.write_bytes(b"x" * (4 * 1024 * 1024 + 1))
            self.assertEqual(run()["category"], "report-over-limit")
            title = "contact missing service fails visibly and retry sends exactly once"
            error = {"message":"Error: expect(a).toBeVisible() PRIVATE", "attachments":[{"body":"SECRET"}],
                     "location":{"file":str(root/"react-app/e2e/journeys/public-journeys.spec.ts"),"line":180}}
            cases = [{"retry":0,"status":"failed","errors":[error,{"message":"unknown PRIVATE"}]},
                     {"retry":1,"status":"timedOut","errors":[{"message":"PRIVATE"}]}]
            spec = {"file":"public-journeys.spec.ts","line":157,"title":title,
                    "tests":[{"projectName":"chromium","results":cases}]}
            report = {"suites":[{"specs":[spec]}], "errors":[{"message":"page.goto: PRIVATE"}]}
            p.write_text(json.dumps(report))
            result=run()
            self.assertEqual(result["counts"], {"total":4,"classified":3,"unknown":1,"omitted":0})
            self.assertEqual(result["firstCaseError"]["assertionLine"],180)
            self.assertEqual(result["wrapperExit"],1)
            self.assertEqual(run("124")["counts"], result["counts"])
            self.assertEqual(run("124")["wrapperExit"],124)
            self.assertEqual(result["completeness"],"partial")
            self.assertEqual(result["errors"][0]["stage"],"report-top-level")
            self.assertTrue(all(s not in json.dumps(result) for s in ("PRIVATE","SECRET",title)))
            self.assertEqual(run(attempt="3")["category"],"missing-report")
            cases[0]["errors"].append("invalid PRIVATE entry")
            p.write_text(json.dumps(report))
            self.assertEqual(run("137")["counts"], {"total":5,"classified":3,"unknown":2,"omitted":0})
            cases[0]["errors"].pop()
            cases[0]["errors"] += [error]*40
            p.write_text(json.dumps(report))
            result=run()
            self.assertEqual(result["counts"]["omitted"],12)
            self.assertEqual(result["completeness"],"partial")
            spec["title"]="unknown case"
            p.write_text(json.dumps(report))
            self.assertEqual(run()["category"],"unusable-report")
            spec["title"]=title
            spec["tests"][0]["projectName"]="firefox"
            p.write_text(json.dumps(report))
            self.assertEqual(run()["category"],"unusable-report")
            report["suites"][0]["specs"].append(spec)
            p.write_text(json.dumps(report))
            self.assertEqual(run()["category"],"unusable-report")

if __name__=="__main__":
    unittest.main()

