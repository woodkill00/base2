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


class SolverTests(unittest.TestCase):
    def setUp(self):
        import hashlib
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        import parity_validator

        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.recipe = Path(directory.name) / 'Dockerfile.candidate'
        command = b'RUN apk add --no-cache $APK_OPTS libffi-dev=3.8.3-r0'
        raw = b'\n' * 7 + command + b'\n\n'
        self.recipe.write_bytes(raw)
        self.digest = hashlib.sha256(raw).hexdigest()
        pin = patch.object(parity_validator, 'LINK_VERIFIED_RECIPES', {self.digest})
        pin.start()
        self.addCleanup(pin.stop)
        self.rows = [
            b'#7 [builder 2/50] ' + command,
            b'#7 0.100 ERROR: unable to select packages:',
            b'#7 0.100   libffi-dev-3.8.4-r0:',
            b'#7 0.100     breaks: world[libffi-dev=3.8.3-r0]',
            b'#7 ERROR: process "withheld" did not complete successfully: exit code: 1',
            b'Dockerfile:8',
        ]

    def check(self, rows, expected=False):
        import json
        result = project(rows, recipe=self.recipe)
        step = result['failedVertices'][0]
        self.assertEqual(step['reasonRetained'], expected)
        self.assertEqual(result['status'], 'classified' if expected else 'located_unclassified')
        if expected:
            self.assertEqual(step['packagePin'], 'libffi-dev=3.8.3-r0')
            self.assertEqual(step['recipeSha256'], self.digest)
            self.assertEqual(step['diagnosticHints'], ['apk_solver_rejected_pin'])
        else:
            self.assertNotIn('packagePin', step)
        for word in ('withheld', 'PRIVATE', 'https://', '/tmp/', 'apk add', '3.8.4'):
            self.assertNotIn(word, json.dumps(result))

    def test_conflict(self):
        self.check(self.rows, True)

    def test_buildkit_preamble_and_parallel_progress(self):
        rows = [b'#0 building with PRIVATE', b'#1 DONE 0.1s'] + self.rows
        rows.insert(4, b'#9 0.12 parallel PRIVATE')
        self.check(rows, True)

    def test_repeat_exit_preserves_first(self):
        result = project(self.rows[-2:] + [b'#7 ERROR: process ended exit code: 2'])
        self.assertEqual(result['failedVertices'][0]['exitCode'], 1)

    def test_missing_package(self):
        self.rows[2] = b'#7 0.100   libffi-dev (no such package):'
        self.rows[3] = self.rows[3].replace(b'breaks:', b'required by:')
        self.check(self.rows, True)

    def test_location_alone_is_not_a_reason(self):
        self.check(self.rows[-2:])
        self.assertEqual(project([])['status'], 'compiler_vertex_unavailable')

    def test_invalid_trace(self):
        for i, bad in (
            (0, self.rows[0] + b' PRIVATE'), (0, self.rows[0].replace(b'3.8.3', b'3.8.2')),
            (0, self.rows[0].replace(b'2/50', b'4/50')),
            (0, self.rows[0].replace(b'#7', b'#07')),
            (0, self.rows[0].replace(b' $APK', b'\t$APK')),
            (1, b'#7 0.11 PRIVATE'), (2, self.rows[2].replace(b'3.8.4', b'3.8.3')),
            (2, b'#7 0.1 PRIVATE:'), (3, self.rows[3].replace(b'#7', b'#9')),
            (3, self.rows[3].replace(b'3.8.3', b'3.8.2')),
            (3, self.rows[3] + b' https://PRIVATE/tmp/'), (3, self.rows[3] + b'\x00'),
            (4, self.rows[4][:-1] + b'2'), (5, b'Dockerfile:9'),
        ):
            with self.subTest(index=i, value=bad):
                self.check(self.rows[:i] + [bad] + self.rows[i+1:])

    def test_ambiguous_or_oversized(self):
        for extra in (self.rows[0], self.rows[3], b'#7 ' + b'x'*65536, b'Dockerfile:8'):
            self.check(self.rows[:4] + [extra] + self.rows[4:])

    def test_untrusted_recipe(self):
        self.recipe.write_bytes(self.recipe.read_bytes() + b' PRIVATE')
        self.check(self.rows)
        self.recipe.unlink()
        self.check(self.rows)

    def test_parallel_vertices_keep_local_reason(self):
        result = project(self.rows[-2:] + [b'#9 0.1 No space left on device',
                                           b'#9 ERROR: process ended exit code: 1'])
        self.assertEqual([s['reasonRetained'] for s in result['failedVertices']], [False, True])
        self.assertEqual(result['status'], 'located_unclassified')
