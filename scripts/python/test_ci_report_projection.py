import copy
import json
from pathlib import Path
import tempfile
import unittest
from ci_grype_evidence import project
from ci_pytest_evidence import summarize
from security_result_adapter import sarif_counts

HASH = "a"*64


class ProjectionTests(unittest.TestCase):
    def test_pytest_keeps_cases_and_drops_fixture_values(self):
        xml = ('<testsuites><testsuite><testcase name="test_sample[NEVER_PUBLISH]" classname="tests.example">'
               '<failure message="NEVER_PUBLISH">NEVER_PUBLISH</failure><system-out>NEVER_PUBLISH</system-out></testcase>'
               '<testcase name="test_ok"/><testcase name="test_skip"><skipped/></testcase></testsuite></testsuites>')
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"test.xml"
            self.assertEqual(summarize(path), {"state":"missing"})
            path.write_text(xml)
            got=summarize(path)
            self.assertEqual(got["failedCases"][0]["test"],"test_sample")
            self.assertEqual(got["counts"],{"passed":1,"failed":1,"error":0,"skipped":1})
            self.assertNotIn("NEVER_PUBLISH",json.dumps(got))
            path.write_text("<!DOCTYPE x [<!ENTITY x 'internal'>]><testsuites/>")
            self.assertEqual(summarize(path),{"state":"invalid"})

    def test_sarif_counts_each_result_and_discards_raw_paths(self):
        def result(v):
            return {"ruleId":"ADVISORY-DEMO-example","level":"note","message":{"text":
                f"A Low vulnerability in deb package: example, version {v} was found at: /NEVER_PUBLISH"}}
        run={"tool":{"driver":{"name":"grype","rules":[{"id":"ADVISORY-DEMO-example",
                "properties":{"security-severity":"7.8"}}]}},"results":[result("1.0"),result("1.1")]}
        data={"version":"2.1.0","runs":[run]}
        normalized={"schemaVersion":1,"family":"dependency","tool":"grype","sourceCommit":"b"*40,
                    "rawArtifactSha256":HASH,"status":"failed","counts":sarif_counts(data,"high")}
        got=project(data,normalized,HASH)
        self.assertEqual(got["status"],"attributed")
        self.assertEqual([r["installedVersion"] for r in got["rows"]],["1.0","1.1"])
        self.assertEqual([r["gateSeverity"] for r in got["rows"]],["high","high"])
        self.assertNotIn("NEVER_PUBLISH",json.dumps(got))
        broken=copy.deepcopy(data); broken["runs"][0]["results"][1]["message"]["text"]="unsafe"
        self.assertEqual(project(broken,normalized,HASH)["unattributedRows"],1)
        with self.assertRaises(ValueError):
            project(data,normalized,"d"*64)


if __name__ == "__main__":
    unittest.main()
