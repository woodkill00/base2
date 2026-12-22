from pathlib import Path
from subprocess import CompletedProcess
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
import probe


class ComparisonTests(TestCase):
    def test_bounded_alternate(self):
        data = b'validated synthetic fixture'
        v = {'definitionsVersion':'123'}
        stable = ((0,0,0),100)
        changed = ((0,1,0),100)
        for failure, events, expected, arms in [
            ('allocation',[stable]*4,'comparison_completed_diagnostic_only',[False,True]),
            ('timeout',[stable]*2,'comparison_control_only',[False]),
            ('other',[stable]*2,'comparison_control_only',[False]),
            ('kill',[stable,changed],'comparison_memory_event',[False]),
            ('allocation',[ValueError()],'comparison_environment_unverified',[]),
        ]:
            with self.subTest(failure=failure, expected=expected):
                invoked = []
                class NativeError(ValueError):
                    pass
                def fixed(argv,*,compare_as):
                    invoked.append(compare_as)
                    if compare_as:
                        return CompletedProcess([],0,b'',b'')
                    if failure=='timeout':
                        raise NativeError()
                    return CompletedProcess([], -9 if failure=='kill' else 2, b'',
                                            b"Can't allocate memory" if failure=='allocation' else b'')
                def scan(content, run):
                    self.assertIs(content,data)
                    return 'clean' if run([]).returncode==0 else 'not clean'
                service = SimpleNamespace(_fixed_run=fixed,_scan=scan,MediaInspectorServiceError=NativeError)
                with patch.object(probe,'get_case',return_value=data), patch.object(probe,'cgroup_events',side_effect=events):
                    out=probe.compare(service,b'',lambda:v,v)
                self.assertEqual((out['status'],invoked),(expected,arms))
                self.assertEqual([r['asMiB'] for r in out['arms']],[1280 if a else 1024 for a in arms])

    def test_host_does_not_project_unjustified_alternate(self):
        from hashlib import sha256
        import json
        from projector import project
        manifest=b'known'
        image, source, transport='sha256:'+'1'*64,'2'*40,'3'*64
        size,digest=probe.FIXTURES[-1]
        base=dict(schemaVersion=1,purpose='diagnostic_only',imageId=image,sourceCommit=source,
                  definitionsContext='fresh',scannerTransportSha256=transport,
                  scannerUid=65534,scannerGid=65534,definitionsVersion='123',
                  definitionsManifestSha256=sha256(manifest).hexdigest(),fixtures=[],
                  comparisonInput={'byteSize':size,'sourceSha256':digest},
                  status='comparison_completed_diagnostic_only',bundleUnchanged=True)
        def arm(cap,state,rc):
            return dict(asMiB=cap,status=state,nativeExit=rc,matchingFileHash=state=='clean',
                        cgroupMemoryCurrentBytes=100)
        def parsed(rows,rc=1):
            return project(json.dumps(dict(base,arms=rows)).encode(),rc,'fresh',image,source,transport,manifest,'123')
        small,big=arm(1024,'allocation_failed',2),arm(1280,'clean',0)
        self.assertEqual(parsed([small,big])['status'],'comparison_completed_diagnostic_only')
        for rows,rc in [([small,big],0),([arm(1024,'scan_incomplete',2),big],1),
                        ([small,dict(big,cgroupMemoryCurrentBytes='secret')],1),([small,big,big],1)]:
            self.assertEqual(parsed(rows,rc)['status'],'diagnostic_missing_or_invalid')

    def test_shell_proof_framing_reaches_the_actual_parser(self):
        import subprocess
        from tempfile import TemporaryDirectory

        launcher = Path(__file__).with_name('run-existing-image.sh').read_text()
        emitter, = (line for line in launcher.splitlines() if line.endswith('> "$tmp/proof"'))
        manifest = b'a' * 64 + b'  main.cvd\n'
        sidecars = b'b' * 64 + b'  main-1.cvd.sign\n'
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / 'fresh').write_bytes(manifest)
            (folder / 'sidecars').write_bytes(sidecars)
            subprocess.run(['bash', '-euc', 'tmp="$1"; fresh="$tmp/fresh"; ' + emitter,
                            'framing-test', tmp], check=True, timeout=5)
            payload = (folder / 'proof').read_bytes()
        self.assertEqual(probe.parse_detached_payload(payload), (manifest, sidecars))
        with self.assertRaises(ValueError):
            probe.parse_detached_payload(manifest + b'---detached---\\n' + sidecars)

    def test_scope_and_launcher_containment(self):
        root=Path(__file__).resolve().parents[3]
        launcher=Path(__file__).with_name('run-existing-image.sh').read_text()
        workflow=(root/'.github/workflows/security.yml').read_text()
        guard=workflow.split('id: inspector-mediainfo-scanner-diagnostic',1)[1].split('timeout-minutes',1)[0]
        for term in ("github.event_name == 'push'", "github.ref == 'refs/heads/test/mediainfo'",
                     "github.event.before == '2e41a871a8caf998c6711c30ac992386e38fa7cf'", "github.run_attempt == 1"):
            self.assertIn(term,guard)
        self.assertIn('prove_detached.sh',launcher)
        self.assertIn('--memory 1536m --memory-swap 1536m',launcher)
        self.assertIn('--network none --cgroupns private',launcher)
        self.assertNotIn('--privileged',launcher)
        self.assertNotIn('docker.sock',launcher)
        self.assertEqual(launcher.count('--cap-add '),3)
        self.assertEqual(launcher.count('--mount '),7)
        self.assertEqual(launcher.count(',readonly'),7)
