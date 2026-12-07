"""Build/CI acceptance against the actual final interpreter, never a host proxy."""
from __future__ import annotations

import argparse
import base64
import hashlib
import importlib
import importlib.metadata
import importlib.util
import io
import json
import os
from pathlib import Path
import platform
import ssl
import stat
import subprocess
import sys
import unittest


SSL_TESTS = (
    'test.test_ssl.SSLObjectTests.test_distrusted_spki',
    'test.test_ssl.SSLObjectTests.test_unwrap',
)


def verify_no_elevated_files(root: Path = Path('/')) -> None:
    # Shell-free equivalent of a complete `find / -xdev` audit. A permission or
    # traversal error is fatal; symlinks and separate mounted filesystems are not
    # followed. No arbitrary path exclusions or ignored errors are permitted.
    assert os.geteuid() == 0, 'Full filesystem audit requires the root build context'
    device = root.stat().st_dev
    pending = [root]
    while pending:
        with os.scandir(pending.pop()) as entries:
            for entry in entries:
                metadata = entry.stat(follow_symlinks=False)
                if metadata.st_dev != device:
                    continue
                assert not (stat.S_ISREG(metadata.st_mode) and metadata.st_mode & 0o6000), (
                    f'SUID/SGID payload remains: {entry.path}'
                )
                if stat.S_ISDIR(metadata.st_mode):
                    pending.append(Path(entry.path))


def verify_runtime() -> dict[str, str]:
    lock = json.loads(Path('/usr/local/share/base2/media-inspector-runtime.lock.json').read_text())
    assert platform.python_version() == lock['pythonVersion'] == '3.15.2'
    assert platform.machine() == 'x86_64'
    assert Path(sys.executable).resolve() == Path('/usr/local/bin/python3.15').resolve()
    assert Path('/usr/bin/python').resolve() == Path(sys.executable).resolve()
    installed = {}
    for stanza in Path('/var/lib/dpkg/status').read_text().strip().split('\n\n'):
        fields = dict(line.split(': ', 1) for line in stanza.splitlines()
                      if ': ' in line and not line[:1].isspace())
        assert fields.get('Status') == 'install ok installed'
        assert fields['Package'] not in installed, 'Duplicate native package record'
        installed[fields['Package']] = fields['Version']
    expected = {item['name']: item['version'] for item in lock['debs'] if 'runtime' in item['roles']}
    assert installed == expected, 'Runtime dpkg inventory differs from the pinned Noble closure'
    assert not any(name.startswith('python') for name in installed), 'Vendor Python package remains'
    assert not Path('/lib/apk/db/installed').exists(), 'Foreign OS package database remains'
    assert 'libexpat1' not in installed, 'Expat package remains in the inspector runtime'
    assert importlib.util.find_spec('pyexpat') is None, 'Expat Python extension is present'
    assert importlib.util.find_spec('_elementtree') is None, 'Native XML extension is present'
    for lib in (Path('/lib'), Path('/usr/lib'), Path('/usr/local/lib')):
        assert not list(lib.rglob('libexpat.so*')), f'Unexpected Expat library under {lib}'
    slices = json.loads(Path('/usr/local/share/base2/native-slices.json').read_text())
    expected_slices = {path: item['name'] for item in lock['debs'] for path in item.get('files', [])}
    assert set(slices) == set(expected_slices), 'Missing or extra native slice payload'
    for name, source in expected_slices.items():
        assert slices[name]['package'] == source
        assert hashlib.sha256(Path('/', name).read_bytes()).hexdigest() == slices[name]['sha256']
    for tool in ('/bin/sh', '/usr/bin/apt-get', '/usr/bin/dpkg', '/usr/bin/apk',
                 '/usr/bin/gcc', '/usr/bin/make', '/usr/bin/getopt'):
        assert not Path(tool).exists(), f'Unexpected runtime executable: {tool}'
    assert importlib.util.find_spec('pip') is None, 'Production must not ship pip'
    assert importlib.util.find_spec('ensurepip') is None, 'Production must not bootstrap pip'
    assert not list(Path('/usr/local').rglob('pip-*.whl')), 'Bundled pip wheel remains'
    assert not list(Path('/usr/local/bin').glob('pip*')), 'Pip executable remains'
    assert not Path('/usr/local/lib/python3.15/test').exists(), 'Upstream fixtures leaked'
    # Import native extension modules, not just each package's pure-Python facade.
    for module in ('_ssl', '_hashlib', '_ctypes', '_cffi_backend', 'PIL._imaging',
                   'cryptography.hazmat.bindings._rust', 'pycparser'):
        importlib.import_module(module)
    expected = {'cffi': '2.1.1', 'cryptography': '50.0.1', 'pillow': '13.0.0',
                'pycparser': '3.0'}
    for package, version in expected.items():
        assert importlib.metadata.version(package) == version
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from PIL import Image

    signing_key = Ed25519PrivateKey.generate()
    message = b'base2 media runtime ABI acceptance'
    signing_key.public_key().verify(signing_key.sign(message), message)
    png = io.BytesIO()
    Image.new('RGB', (2, 2), 'red').save(png, format='PNG')
    png.seek(0)
    with Image.open(png) as decoded:
        decoded.load()
        assert decoded.size == (2, 2)
    assert importlib.util.find_spec('pypdf') is None
    from api.services.media_inspector_pdf import generate_inspector_pdf_preview, inspector_qpdf_version
    assert inspector_qpdf_version() == lock['qpdf']['version'] == '12.4.3'
    derivative = generate_inspector_pdf_preview(content=base64.b64decode('JVBERi0xLjQKMSAwIG9iago8PCAvVHlwZSAvQ2F0YWxvZyAvUGFnZXMgMiAwIFIgPj4KZW5kb2JqCjIgMCBvYmoKPDwgL1R5cGUgL1BhZ2VzIC9Db3VudCAxIC9LaWRzIFszIDAgUl0gPj4KZW5kb2JqCjMgMCBvYmoKPDwgL1R5cGUgL1BhZ2UgL1BhcmVudCAyIDAgUiAvTWVkaWFCb3ggWzAgMCA3MiA3Ml0gL1Jlc291cmNlcyA8PCA+PiA+PgplbmRvYmoKeHJlZgowIDQKMDAwMDAwMDAwMCA2NTUzNSBmIAowMDAwMDAwMDA5IDAwMDAwIG4gCjAwMDAwMDAwNTggMDAwMDAgbiAKMDAwMDAwMDExNSAwMDAwMCBuIAp0cmFpbGVyCjw8IC9TaXplIDQgL1Jvb3QgMSAwIFIgPj4Kc3RhcnR4cmVmCjIwMQolJUVPRgo='))
    assert derivative.content.startswith(b'%PDF-')
    provenance = json.loads(Path('/usr/local/share/base2/qpdf.bom.json').read_text())['components'][0]
    entries = {p['name']: p['value'] for p in provenance['properties']}
    assert entries['base2:source:archiveSha256'] == lock['qpdf']['sha256']
    for name in ('/usr/bin/base2-qpdf-preview', '/usr/local/lib/libqpdf.so.30.4.3',
                 '/usr/local/lib/libqpdf.so.30'):
        assert entries[f'base2:file:sha256:{name}'] == hashlib.sha256(Path(name).read_bytes()).hexdigest()
    setpriv = json.loads(Path('/usr/local/share/base2/setpriv.bom.json').read_text())['components'][0]
    assert setpriv['version'] == lock['setpriv']['version']
    assert setpriv['hashes'][0]['content'] == hashlib.sha256(Path('/usr/bin/setpriv').read_bytes()).hexdigest()
    assert subprocess.check_output(['/usr/bin/setpriv', '--version'], text=True).strip() == (
        f'setpriv from util-linux {setpriv["version"]}')
    for binary in ('setpriv', 'clamscan', 'ffmpeg', 'ffprobe'):
        option = '--version' if binary in ('setpriv', 'clamscan') else '-version'
        subprocess.run([f'/usr/bin/{binary}', option], check=True,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20)
    return {'python': platform.python_version(), 'openssl': ssl.OPENSSL_VERSION,
            'executable': str(Path(sys.executable).resolve())}


class TLS12MemoryBIOAcceptance(unittest.TestCase):
    def runTest(self) -> None:
        # OpenSSL 4 removed version-specific methods, not TLS 1.2 support.
        # Exercise the patched HAS_TLSv1_2 flag and actual version negotiation.
        self.assertTrue(ssl.HAS_TLSv1_2)
        upstream = importlib.import_module('test.test_ssl')
        client_context, server_context, hostname = upstream.testing_context()
        for context in (client_context, server_context):
            context.minimum_version = ssl.TLSVersion.TLSv1_2
            context.maximum_version = ssl.TLSVersion.TLSv1_2
        client, server, *_ = upstream.connected_bio_pair(client_context, server_context, hostname)
        self.assertEqual(client.version(), 'TLSv1.2')
        self.assertEqual(server.version(), 'TLSv1.2')


class TLSVersionConstantAcceptance(unittest.TestCase):
    def runTest(self) -> None:
        # Ubuntu OpenSSL 3 uses the original distinct, version-specific methods.
        self.assertLess(ssl.OPENSSL_VERSION_INFO, (4,))
        for name, supported in (('PROTOCOL_TLSv1', ssl.HAS_TLSv1),
                                ('PROTOCOL_TLSv1_1', ssl.HAS_TLSv1_1),
                                ('PROTOCOL_TLSv1_2', ssl.HAS_TLSv1_2)):
            with self.subTest(name=name):
                self.assertTrue(supported)
                method = getattr(ssl, name)
                self.assertIsInstance(method, ssl._SSLMethod)
                self.assertIsNot(method, ssl.PROTOCOL_TLS)


def verify_ssl(cpython_tests: str) -> None:
    # Only the upstream test package is mounted: stdlib and _ssl stay native to
    # the final native runtime. The compromised-chain regression requires code 28.
    sys.path.insert(0, cpython_tests)
    suite = unittest.defaultTestLoader.loadTestsFromNames(SSL_TESTS)
    suite.addTest(TLSVersionConstantAcceptance())
    suite.addTest(TLS12MemoryBIOAcceptance())
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    assert result.testsRun == len(SSL_TESTS) + 2
    assert result.wasSuccessful() and not result.skipped, 'SSL regression did not pass completely'


def main() -> None:
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--audit-elevated-files', action='store_true')
    mode.add_argument('--runtime-user', type=int, choices=(65534,))
    parser.add_argument('--cpython-tests')
    args = parser.parse_args()
    if args.audit_elevated_files:
        if args.cpython_tests:
            parser.error('SSL checks require the nonroot runtime context')
        verify_no_elevated_files()
        print('Verified complete immutable-image SUID/SGID audit')
        return
    assert os.geteuid() == os.getegid() == args.runtime_user, 'Expected nonroot decoder identity'
    identity = verify_runtime()
    identity.update(uid=str(os.geteuid()), gid=str(os.getegid()))
    if args.cpython_tests:
        verify_ssl(args.cpython_tests)
    print(json.dumps(identity, sort_keys=True))


if __name__ == '__main__':
    main()
