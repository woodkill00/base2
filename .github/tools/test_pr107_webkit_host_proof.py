import hashlib
import json
import runpy
import unittest
from pathlib import Path

rows = runpy.run_path(str(Path(__file__).with_name("adjacent-host-proof.py")))["rows"]

AWS = "7.0.0-1018-aws"
AZURE = "7.0.0-1020-azure"

def marker(kernel=AWS, browser=None, version="26.0", forged=False):
    pre = {"environment": {"lang":"en","dir":"ltr","fontSize":"16px","forced":False,"light":True,"motion":False,"layout":None}, "runtime": {"browserVersion": version, "platform": "linux",
        "architecture": "x64", "kernel": kernel, "node": "v24.20.0",
        "runnerImage": "ubuntu24", "runnerVersion": "20261129.29.1", "fontsHash": "f"*64}}
    if browser is not None:
        pre["browser"] = browser
    serialized = json.dumps(pre,separators=(",",":"))
    digest = hashlib.sha256(serialized.encode()).hexdigest()
    return b"sequence-environment-evidence "+json.dumps(
        {"schemaVersion":1, "environmentHash": "0"*64 if forged else digest,
         "serializedPreimage": serialized}).encode()

class WebKitProof(unittest.TestCase):
    def test_device_default_can_be_recorded_with_exact_webkit_selection(self):
        for kernel in (AWS, AZURE):
            raw=marker(kernel)
            self.assertEqual(rows(raw,"other"), [])
            got, = rows(raw,"webkit",kernel)
            self.assertEqual(got["engine"], "webkit")
            self.assertEqual(got["runtimeFields"]["kernel"], kernel)
            self.assertEqual(json.loads(raw.split(b" ",1)[1])["environmentHash"],
                             got["environmentHash"])
            self.assertEqual(set(got), {"engine", "runtimeFields", "environmentHash", "serializedPreimage"})

    def test_wrong_kernel_version_explicit_browser_and_forgery_rejected(self):
        for raw in (marker(AZURE),marker(browser="firefox"),marker(version="99"),marker(forged=True)):
            self.assertEqual(rows(raw,"webkit",AWS), [])
        self.assertEqual(rows(marker(),"webkit"), [])

    def test_explicit_webkit_is_still_supported(self):
        self.assertEqual(len(rows(marker(browser="webkit"),"other")), 1)

if __name__ == "__main__":
    unittest.main()
