from contextlib import redirect_stdout
from email.utils import parsedate_to_datetime
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import io
import json
from pathlib import Path
import re
import subprocess
import sys
from subprocess import CompletedProcess
from tempfile import TemporaryDirectory
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch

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

    def test_actual_probe_stdout_round_trips_into_projector_cli(self):
        image, source = 'sha256:'+'1'*64, '2'*40
        for mode, observed, fail_large, final in [
            ('baked', '28123', False, 'passed_diagnostic_only'),
            ('fresh', '28218', False, 'passed_diagnostic_only'),
            ('baked', '28123', True, 'not_completed'),
            ('fresh', '28218', True, 'not_completed'),
            ('fresh', '28217', False, 'diagnostic_startup_failed'),
            ('fresh', '28218', True, 'comparison_completed_diagnostic_only'),
            ('fresh', '28218', True, 'comparison_definitions_changed'),
            ('baked', '-', False, 'diagnostic_startup_failed'),
        ]:
            with self.subTest(mode=mode, observed=observed, failure=fail_large), TemporaryDirectory() as name:
                root = Path(name)
                dbase = root / 'db'
                dbase.mkdir()
                baked = {}
                for stem in ('main','daily','bytecode'):
                    f = dbase / (stem + ('.cld' if mode == 'fresh' and stem == 'daily' else '.cvd'))
                    value = f'{mode}:{stem}'.encode()
                    f.write_bytes(value)
                    baked[stem] = f.name, sha256(value).hexdigest()
                manifest = ''.join(f'{digest}  {file}\n' for file, digest in baked.values()).encode()
                transport, scanner = root / 'transport.py', root / 'clamscan'
                transport.write_bytes(b'test-only transport identity')
                scanner.write_bytes(b'test-only scanner identity')
                transport_sha, binary_sha = (sha256(p.read_bytes()).hexdigest() for p in (transport, scanner))
                paths = {'/diagnostic-transport.py': transport, '/usr/bin/clamscan': scanner,
                         '/var/lib/clamav': dbase, '/diagnostic-fixture.mp4': SOURCE, '/diagnostic-frozen-bundle.py': root/'snapshot.py'}
                comparison = final.startswith('comparison_')
                expected = '-' if mode == 'baked' else '28218'
                stdout = io.StringIO()
                launches = []

                class ScanError(ValueError):
                    pass

                def fixed(argv, **kwargs):
                    if argv[0] == '/usr/bin/python':
                        return CompletedProcess(argv, 0, b'65534 65534 65534 65534 []\n', b'')
                    if '--version' in argv:
                        return CompletedProcess(argv, 0, b'ClamAV 1.5.5/28123/Sun Dec 20 12:00:00 2026\n', b'')
                    failed = (not kwargs['compare_as']) if comparison else (fail_large and launches == [1793, 26214400])
                    return CompletedProcess(argv, 2 if failed else 0, b'',
                                            b"mock: Can't allocate memory" if failed else b'')

                def scan(content, run):
                    launches.append(len(content))
                    result = run(['/usr/bin/clamscan'])
                    if result.returncode != 0:
                        raise ScanError('private mock output')
                    return 'clean'

                version = Mock(return_value={'version': '1.5.5', 'definitionsVersion': observed})
                native = SimpleNamespace(
                    SCANNER_ADDRESS_SPACE_BYTES=1073741824, MAX_RUNNER_OUTPUT=15728640,
                    CLAM_VERSION=re.compile(r'^ClamAV ([^/]+)/([0-9]+)/(.+)$'),
                    parsedate_to_datetime=parsedate_to_datetime, _scanner_health=version,
                    _fixed_run=fixed, _scan=scan, MediaInspectorServiceError=ScanError,
                )
                args = ['probe.py', mode, image, source, transport_sha, expected]
                if comparison:
                    args.append('compare-fresh')
                signed = manifest+b'---detached---\n'+b'fake readonly proof\n' if comparison else manifest
                bundle = SimpleNamespace(snapshot=Mock(side_effect=[{'private': 1}, {'private': 2 if final=='comparison_definitions_changed' else 1}]))
                native_modules = [native,bundle] if comparison else [native]
                with patch.object(probe.os, 'statvfs', return_value=SimpleNamespace(f_flag=probe.os.ST_RDONLY)), \
                        patch.object(sys, 'argv', args), patch.object(sys, 'path', list(sys.path)), \
                        patch.object(sys, 'stdin', SimpleNamespace(buffer=io.BytesIO(signed))), \
                        patch.object(probe, 'Path', side_effect=paths.__getitem__), \
                        patch.object(probe, 'DISTRIBUTION_BINARY', binary_sha), patch.object(probe, 'BAKED', baked), \
                        patch.object(probe, 'spec_from_file_location'), patch.object(probe, 'module_from_spec', side_effect=native_modules), \
                        patch.object(probe, 'cgroup_events', return_value=((0,0,0),100)), \
                        redirect_stdout(stdout):
                    probe_exit = probe.main()
                raw, defs, out = (root / file for file in ('raw.json', 'manifest.sha256', 'result.json'))
                raw.write_text(stdout.getvalue())
                defs.write_bytes(manifest)
                cli = subprocess.run([
                    sys.executable, '-B', str(Path(probe.__file__).with_name('projector.py')),
                    str(raw), str(probe_exit), mode, image, source, transport_sha, str(defs), expected, str(out),
                ], check=False, timeout=5)
                receipt = json.loads(out.read_text())
                self.assertEqual(receipt['status'], final)
                self.assertEqual(cli.returncode, 0 if final == 'passed_diagnostic_only' else 1)
                self.assertEqual(probe_exit, cli.returncode)
                if final == 'diagnostic_startup_failed':
                    self.assertEqual(launches, [])
                    self.assertEqual(receipt['startupFailure'], 'definitions_health_identity')
                    self.assertNotIn('definitionsVersion', receipt)
                    self.assertEqual(receipt['fixtures'], [])
                elif comparison:
                    self.assertEqual(receipt['definitionsVersion'], observed)
                    self.assertEqual(launches, [26214400, 26214400])
                    self.assertEqual([(arm['asMiB'], arm['status']) for arm in receipt['arms']],
                                     [] if final=='comparison_definitions_changed' else
                                     [(1024, 'allocation_failed'), (1280, 'clean')])
                    self.assertEqual(receipt['fixtures'], [])
                    self.assertEqual(receipt['bundleUnchanged'], final!='comparison_definitions_changed')
                    self.assertNotIn('private', out.read_text())
                else:
                    self.assertEqual(receipt['definitionsVersion'], observed)
                    self.assertEqual(launches, [1793, 26214400])
                    self.assertEqual(receipt['fixtures'][-1]['status'], 'allocation_failed' if fail_large else 'clean')
                self.assertNotIn('private mock output', out.read_text())
                self.assertNotIn("Can't allocate memory", out.read_text())
                if mode == 'baked':
                    for call in version.call_args_list:
                        self.assertEqual(call.kwargs['now']().isoformat(), '2026-12-20T13:00:00+00:00')
                        self.assertIs(call.kwargs['run'], fixed)
                else:
                    self.assertTrue(all(call.kwargs == {'run': fixed} for call in version.call_args_list))

    def test_diagnostic_runner_pins_child_timezone_without_forwarding_host_environment(self):
        names = ('api', 'api.services', 'api.services.media_inspector_service')
        mods = {name: ModuleType(name) for name in names}
        for name in names[:2]:
            mods[name].__path__ = []
        for attr, value in dict(CLAM_VERSION=None, MAX_RUNNER_OUTPUT=15728640, SANDBOX_PREFIX=[],
                                SCANNER_ADDRESS_SPACE_BYTES=1073741824, MediaInspectorServiceError=ValueError,
                                _limits=None, _scanner_health=None, _scanner_limits=None,
                                parsedate_to_datetime=parsedate_to_datetime).items():
            setattr(mods[names[-1]], attr, value)
        spec = spec_from_file_location('_test_diagnostic_transport', Path(probe.__file__).with_name('transport.py'))
        transport = module_from_spec(spec)
        with patch.dict(sys.modules, mods):
            spec.loader.exec_module(transport)
        native = CompletedProcess([], 0)
        with patch.object(transport.subprocess, 'run', return_value=native) as called:
            transport._fixed_run(['/usr/bin/clamscan', '--version'], scanner_memory=True)
        self.assertEqual(called.call_args.kwargs['env'], {
            'PATH': '/usr/bin:/bin', 'LC_ALL': 'C', 'TZ': 'UTC', 'HOME': '/nonexistent',
            'LD_LIBRARY_PATH': '/usr/local/lib', 'PYTHONPATH': '/app/vendor:/app',
        })


if __name__ == '__main__':
    unittest.main()
