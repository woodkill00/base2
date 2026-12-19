from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from required_visual_failure_details import retain_adjacent_child_failure, LIMIT

class AdjacentChildFailure(unittest.TestCase):
    def test_exact_child_log_and_fail_closed_cases(self):
        fixed={"check":"workspace-visual-release","case":None,
               "cause":"first-native-cause-unavailable","runId":"33","runAttempt":1}
        with TemporaryDirectory() as d:
            root=Path(d); lane=root/".artifacts/adjacent-required-chromium/33-1/workspace"
            lane.mkdir(parents=True)
            child=lane/"native.private.log"
            def run(row=fixed):
                return retain_adjacent_child_failure(row,root,run="33",attempt="1")
            self.assertEqual(run()["childEvidence"],"unavailable")
            child.write_bytes("  1) [chromium-desktop] x.spec.ts:42:7 \u203a untrusted title\nError: toHaveScreenshot secret\n".encode())
            child.chmod(0o600)
            self.assertEqual(run()["case"],{"browser":"chromium","line":42})
            self.assertEqual(run()["cause"],"still-image-assertion")
            self.assertNotIn("secret", repr(run()))
            self.assertEqual(run({**fixed,"runId":"34"}),{**fixed,"runId":"34"})
            self.assertEqual(run({**fixed,"cause":"sequence-binding"})["cause"],"sequence-binding")
            child.write_bytes(b"x"*(LIMIT+1))
            self.assertEqual(run()["childEvidence"],"unsafe-or-over-budget")
            child.unlink()
            child.symlink_to("/dev/null")
            self.assertEqual(run()["childEvidence"],"unavailable")
