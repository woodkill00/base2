"""Exercise native acceptance logic against a synthetic filesystem and identity."""
from __future__ import annotations

import hashlib
import importlib
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

from api.services import media_inspector_pdf as pdf
from api.tests import media_inspector_runtime_acceptance as runtime


@pytest.fixture
def inspector_runtime(tmp_path, monkeypatch):
    expected_qpdf = ('/usr/bin/base2-qpdf-preview', '/usr/local/lib/libqpdf.so.30.4.3',
                     '/usr/local/lib/libqpdf.so.30')
    lock = {
        'pythonVersion': '3.15.2',
        'debs': [{'name': 'util-linux', 'version': '1', 'roles': ['runtime'],
                  'files': ['usr/bin/setpriv']}],
        'qpdf': {'version': '12.4.3', 'sha256': 'a' * 64},
        'setpriv': {'version': '2.41'},
    }

    def host_path(*names):
        path = Path(*names)
        assert path.is_absolute()
        return tmp_path / path.relative_to('/')

    def write(path, data):
        f = host_path(path)
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(data)
        return hashlib.sha256(data).hexdigest()

    def record(path, data):
        write(path, json.dumps(data).encode())

    write('/usr/local/bin/python3.15', b'fixture executable')
    host_path('/usr/bin').mkdir()
    host_path('/usr/bin/python').symlink_to(host_path('/usr/local/bin/python3.15'))
    write('/var/lib/dpkg/status', b'Package: util-linux\nStatus: install ok installed\nVersion: 1\n')
    setpriv_hash = write('/usr/bin/setpriv', b'fixture setpriv')
    properties = [{'name': 'base2:source:archiveSha256', 'value': lock['qpdf']['sha256']}]
    properties += [
        {'name': f'base2:file:sha256:{name}', 'value': write(name, name.encode())}
        for name in expected_qpdf
    ]
    root = '/usr/local/share/base2/'
    record(root + 'media-inspector-runtime.lock.json', lock)
    record(root + 'native-slices.json', {'usr/bin/setpriv': {'package': 'util-linux', 'sha256': setpriv_hash}})
    record(root + 'qpdf.bom.json', {'components': [{'properties': properties}]})
    record(root + 'setpriv.bom.json', {'components': [{
        'version': lock['setpriv']['version'], 'hashes': [{'content': setpriv_hash}],
    }]})

    imports = []
    hidden = {'pyexpat', '_elementtree', 'pip', 'ensurepip', 'pypdf'}

    def find_spec(name):
        return None if name in hidden else importlib.util.find_spec(name)

    def load_native(name):
        imports.append(name)
        return importlib.import_module(name)

    wheels = {'cffi': '2.1.1', 'cryptography': '50.0.1', 'pillow': '13.0.0', 'pycparser': '3.0'}
    monkeypatch.setattr(runtime, 'Path', host_path)
    monkeypatch.setattr(runtime, 'sys', SimpleNamespace(executable='/usr/local/bin/python3.15'))
    monkeypatch.setattr(runtime, 'platform', SimpleNamespace(
        python_version=lambda: '3.15.2', machine=lambda: 'x86_64',
    ))
    monkeypatch.setattr(runtime, 'importlib', SimpleNamespace(
        util=SimpleNamespace(find_spec=find_spec),
        metadata=SimpleNamespace(version=wheels.__getitem__),
        import_module=load_native,
    ))
    monkeypatch.setattr(pdf, 'inspector_qpdf_version', lambda: '12.4.3')

    def preview(*, content):
        assert content.startswith(b'%PDF-')
        return pdf.SafeDerivative(b'%PDF-1.4\nfixture', 'application/pdf', None, None)

    monkeypatch.setattr(pdf, 'generate_inspector_pdf_preview', preview)
    subprocess_calls = []

    def version_report(argv, *, text):
        assert text and argv == ['/usr/bin/setpriv', '--version']
        return 'setpriv from util-linux 2.41\n'

    def run(argv, **kwargs):
        assert kwargs['check'] and kwargs['timeout'] == 20
        subprocess_calls.append(argv)

    monkeypatch.setattr(runtime, 'subprocess', SimpleNamespace(
        check_output=version_report, run=run, PIPE=-1,
    ))
    monkeypatch.setattr(runtime, 'os', SimpleNamespace(geteuid=lambda: 65534, getegid=lambda: 65534))
    return SimpleNamespace(write=write, imports=imports, subprocess_calls=subprocess_calls, hidden=hidden)


def test_runtime_invokes_all_required_payload_checks(inspector_runtime, monkeypatch, capsys):
    monkeypatch.setattr(sys, 'argv', ['acceptance', '--runtime-user', '65534'])
    runtime.main()
    receipt = json.loads(capsys.readouterr().out)
    assert receipt['uid'] == receipt['gid'] == '65534'
    assert receipt['python'] == '3.15.2'
    assert inspector_runtime.imports == [
        '_ssl', '_hashlib', '_ctypes', '_cffi_backend', 'PIL._imaging',
        'cryptography.hazmat.bindings._rust', 'pycparser',
    ]
    assert inspector_runtime.subprocess_calls == [
        ['/usr/bin/setpriv', '--version'], ['/usr/bin/clamscan', '--version'],
        ['/usr/bin/ffmpeg', '-version'], ['/usr/bin/ffprobe', '-version'],
    ]


@pytest.mark.parametrize(('path', 'contents', 'message'), [
    ('/var/lib/dpkg/status',
     b'Package: util-linux\nStatus: install ok installed\nVersion: 2\n',
     'pinned Noble closure'),
    ('/lib/apk/db/installed', b'fixture', 'Foreign OS package database'),
    ('/usr/bin/apt-get', b'fixture', 'Unexpected runtime executable'),
    ('/usr/bin/base2-qpdf-preview', b'different fixture', None),
    ('/usr/bin/setpriv', b'different fixture', None),
])
def test_runtime_rejects_inventory_and_payload_drift(inspector_runtime, path, contents, message):
    inspector_runtime.write(path, contents)
    with pytest.raises(AssertionError, match=message):
        runtime.verify_runtime()


def test_runtime_rejects_xml_extension(inspector_runtime, monkeypatch):
    original = runtime.importlib.util.find_spec
    monkeypatch.setattr(runtime.importlib.util, 'find_spec', lambda name: object() if name == 'pyexpat' else original(name))
    with pytest.raises(AssertionError, match='Expat Python extension'):
        runtime.verify_runtime()
