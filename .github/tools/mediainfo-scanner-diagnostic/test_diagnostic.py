from hashlib import sha256
import json
from pathlib import Path
from subprocess import CompletedProcess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

import probe
from projector import project

SOURCE = Path(__file__).resolve().parents[3] / 'api/experiments/mediainfo/fixtures/rot90-synthetic.mp4'


class Tests(unittest.TestCase):
    def test_exact_fixture_controls(self):
        seed = SOURCE.read_bytes()
        for size, digest in probe.FIXTURES:
            data = probe.get_case(seed, size, digest)
            self.assertEqual((len(data), sha256(data).hexdigest()), (size, digest))
        with self.assertRaises(ValueError):
            probe.get_case(seed[:-1], *probe.FIXTURES[1])

    def test_distinct_manifest_rejects_wrong_or_duplicated_files(self):
        with TemporaryDirectory() as cwd:
            root = Path(cwd)
            rows = []
            for name in ('main.cvd', 'daily.cld', 'bytecode.cvd'):
                (root / name).write_bytes(name.encode())
                rows.append(f'{sha256(name.encode()).hexdigest()}  {name}\n')
            manifest = ''.join(rows).encode()
            self.assertEqual(probe.database_digest(manifest, root), sha256(manifest).hexdigest())
            with self.assertRaises(ValueError):
                probe.tokenize_manifest((rows[0]+rows[0]+rows[2]).encode())
            (root / 'daily.cld').write_bytes(b'wrong fixture')
            with self.assertRaises(ValueError):
                probe.database_digest(manifest, root)

    def test_native_categories_do_not_echo_child(self):
        class Error(ValueError):
            pass
        for rc, data, verdict, want in [
            (0, b'benign matching completion', 'clean', 'clean'),
            (2, b'synthetic allocator: Cannot allocate memory', None, 'allocation_failed'),
            (2, b'private mock status', None, 'scan_incomplete'),
            (None, b'', None, 'executor_unavailable'),
        ]:
            def fixed(*_, **__):
                if rc is None:
                    raise Error('synthetic private text')
                return CompletedProcess([], rc, data, b'')
            def run(content, run):
                run([])
                if verdict is None:
                    raise Error('synthetic private text')
                return verdict
            got = probe.result(SimpleNamespace(_fixed_run=fixed, _scan=run, MediaInspectorServiceError=Error), b'synthetic')
            self.assertEqual(got, dict(status=want, nativeExit=rc, matchingFileHash=want == 'clean'))

    def test_host_projector_rejects_fabricated_or_leaky_pass(self):
        context, image, source, transport, manifest, serial = 'fresh', 'sha256:'+'1'*64, '2'*40, '3'*64, b'known', '28218'
        example = dict(schemaVersion=1, purpose='diagnostic_only', imageId=image, sourceCommit=source,
                       definitionsContext=context, scannerTransportSha256=transport,
                       scannerUid=65534, scannerGid=65534, definitionsVersion=serial,
                       definitionsManifestSha256=sha256(manifest).hexdigest(), status='passed_diagnostic_only',
                       fixtures=[dict(byteSize=n, sourceSha256=h, status='clean', nativeExit=0, matchingFileHash=True)
                                 for n, h in probe.FIXTURES])
        def p(value, rc=0):
            return project(json.dumps(value).encode(),rc,context,image,source,transport,manifest,serial)
        self.assertEqual(p(example)['status'], 'passed_diagnostic_only')
        for value in (dict(example, raw='forbidden'),dict(example, fixtures=example['fixtures'][:1]),
                      dict(example, definitionsContext='baked'),dict(example, definitionsManifestSha256='4'*64)):
            self.assertEqual(p(value)['status'], 'diagnostic_missing_or_invalid')
        self.assertEqual(p(example,124)['status'], 'deadline_or_container_terminated')

    def test_host_retains_a_typed_failure_only_for_exact_bound_context(self):
        image, source, transport, manifest, serial = 'sha256:'+'1'*64, '2'*40, '3'*64, b'frozen', '28100'
        data = dict(schemaVersion=1, purpose='diagnostic_only', imageId=image, sourceCommit=source,
                    definitionsContext='baked', scannerTransportSha256=transport,
                    scannerUid=65534, scannerGid=65534, definitionsVersion=serial,
                    definitionsManifestSha256=sha256(manifest).hexdigest(), status='not_completed',
                    fixtures=[dict(byteSize=n, sourceSha256=h, status=state, nativeExit=rc,
                                   matchingFileHash=(rc == 0))
                              for (n,h), state, rc in zip(probe.FIXTURES, ('clean', 'allocation_failed'), (0,2))])
        def p(value, context):
            return project(json.dumps(value).encode(),1,context,image,source,transport,manifest,'-')
        self.assertEqual(p(data, 'baked')['fixtures'][-1]['status'], 'allocation_failed')
        self.assertEqual(p(data, 'fresh')['status'], 'diagnostic_missing_or_invalid')
        self.assertEqual(p(dict(data, status='passed_diagnostic_only'), 'baked')['status'],
                         'diagnostic_missing_or_invalid')


if __name__ == '__main__':
    unittest.main()
