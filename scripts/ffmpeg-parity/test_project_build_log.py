import unittest

from project_build_log import project


class ProjectBuildLogTests(unittest.TestCase):
    def test_jpeg_xl_phase_receipt_keeps_first_failure_and_rejects_unknown_labels(self):
        rows = [
            b"#8 [3/8] RUN bash /base2-jpeg-xl-layer.sh",
            b"#8 0.1 BASE2_JXL_PHASE highway-download started",
            b"#8 0.2 BASE2_JXL_PHASE highway-download failed exit=22",
            b"#8 0.3 BASE2_JXL_PHASE highway-download failed exit=23",
            b"#8 0.4 BASE2_JXL_PHASE unsafe-input failed exit=44",
            b"#8 ERROR: process did not complete successfully: exit code: 22",
        ]
        step = project(rows)["failedVertices"][0]
        self.assertEqual(["libjxl"], step["candidateComponents"])
        self.assertEqual({"highway-download": {"status": "failed", "exitCode": 22}},
                         step["jpegXlPhases"])
