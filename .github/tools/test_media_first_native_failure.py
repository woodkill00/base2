import json
import unittest
from media_first_native_failure import CHECK, project, publish_before_artifact
BOUND = dict(source="a"*40, tree="b"*40, run="49762477548", attempt=1)
CASE = "1) [chromium-compact] > media/media-release.spec.ts:500:7 > media library is accessible responsive and visually reviewed"
START = "=== attempt 1 exit 7 ===\n"
RESULT = '{"key":"native-result","value":{"exit":7,"signal":null}}'

class FirstMediaFailureTests(unittest.TestCase):
    def receipt(self, body):
        return project(body.encode(), **BOUND)

    def test_unstructured_error_safe_bound_identity(self):
        result=self.receipt(START+CASE+"\nError: expect(locator) some SECRET_TOKEN and /very/private/path\n"+RESULT)
        self.assertEqual((result["check"],result["caseId"],result["browserProject"],result["cause"]),
                         (CHECK,"media-library","chromium-compact","native-assertion"))
        self.assertEqual((result["wrapperExit"],result["nativeExit"]),(7,7))
        self.assertEqual(result["sourceCommit"],BOUND["source"])
        self.assertNotIn("SECRET_TOKEN",json.dumps(result))
        self.assertNotIn("/very/private",json.dumps(result))

    def test_reference_refusal_precedes_later_errors_and_retry(self):
        result=self.receipt(START+CASE+"\nSequence media-picker 003 needs an independently approved reference\n"+
              "Error: later error\n"+RESULT+"\n=== attempt 2 exit 0 ===\n"+
              '{"key":"native-result","value":{"exit":0,"signal":null}}')
        self.assertEqual((result["caseId"],result["cause"],result["nativeExit"]),("media-picker","reference-refused",7))

    def test_native_absence_distinct_from_outer_exit(self):
        result=self.receipt(START+"23 passed, 1 failed\n")
        self.assertEqual(result["cause"],"first-native-cause-unavailable")
        self.assertEqual(result["wrapperExit"],7)
        self.assertIsNone(result["nativeExit"])

    def test_duplicate_native_outcomes_not_verified(self):
        self.assertIsNone(self.receipt(START+RESULT+"\n"+RESULT)["nativeExit"])

    def test_unknown_case_private(self):
        result=self.receipt(START+CASE.replace("media library is accessible responsive and visually reviewed",
                                             "tmp secret token")+"\nError: impossible service response credential")
        self.assertIsNone(result["caseId"])
        self.assertEqual(result["cause"],"native-error-unclassified")
        self.assertNotIn("credential",json.dumps(result))

    def test_safe_output_precedes_artifact_failure(self):
        receipt=self.receipt(START+CASE+"\nSequence media-library 003 needs an independently approved reference\n"+RESULT)
        sink=[]
        def record(text,flush):
            self.assertTrue(flush)
            sink.append(text)
        def unavailable():
            raise OSError("simulated artifact write/upload failure")
        with self.assertRaises(OSError):
            publish_before_artifact(receipt, unavailable, emit=record)
        self.assertEqual(len(sink),1)
        self.assertIn('"caseId": "media-library"',sink[0])
        self.assertIn('"nativeExit": 7',sink[0])
        self.assertNotIn("artifact write",sink[0])
