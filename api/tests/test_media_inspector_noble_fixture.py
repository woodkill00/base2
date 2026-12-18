"""Offline contract tests; the hosted build still verifies the real packages."""
from __future__ import annotations

import hashlib
import json
import lzma
import shutil
import subprocess
import sys
from types import SimpleNamespace

import pytest

from api.tests import media_inspector_build_inputs as build
from api.tests import media_inspector_noble_inputs as noble


def digest(data):
    return hashlib.sha256(data).hexdigest()


def fixture_lock(debs):
    return {'repository': {'signer': noble.ARCHIVE_KEY, 'suite': 'noble'},
            'platform': 'linux/amd64', 'debs': debs}


@pytest.mark.parametrize('defect', [None, 'signer', 'suite', 'missing-index', 'mutable', 'digest', 'length'])
def test_index_chain_requires_key_suite_digest_and_length(tmp_path, monkeypatch, defect):
    index = lzma.compress(
        b'Package: tiny\nVersion: 1\nArchitecture: amd64\nFilename: pool/main/t/tiny/tiny_1_amd64.deb\n'
        b'Description: fixture\n continuation: ignored\n\n'
    )
    sha = '0' * 64 if defect == 'digest' else digest(index)
    size = len(index) + 1 if defect == 'length' else len(index)
    release = (
        '-----BEGIN PGP SIGNED MESSAGE-----\nHash: SHA256\n\n'
        f'Suite: {"wrong" if defect == "suite" else "noble"}\n'
        f'Acquire-By-Hash: {"no" if defect == "mutable" else "yes"}\n'
        f'SHA256:\n {sha} {size} {noble.INDEX if defect != "missing-index" else "other"}\n'
        '-----BEGIN PGP SIGNATURE-----\n'
    ).encode()
    seen = []

    def transfer(url, path):
        seen.append(url)
        path.write_bytes(release if url.endswith('/InRelease') else index)

    def signature(argv, *, text):
        assert text and argv[:5] == ['gpgv', '--status-fd', '1', '--keyring', noble.KEYRING]
        fingerprint = 'F' * 40 if defect == 'signer' else noble.ARCHIVE_KEY
        return f'[GNUPG:] VALIDSIG {fingerprint} 1 2 3\n'

    monkeypatch.setattr(noble, 'get', transfer)
    monkeypatch.setattr(noble, 'subprocess', SimpleNamespace(check_output=signature))
    if defect:
        with pytest.raises(ValueError):
            noble.signed_records('noble', tmp_path)
    else:
        entries, receipt = noble.signed_records('noble', tmp_path)
        assert entries[('tiny', '1', 'amd64')]['Description'] == 'fixture'
        assert receipt == {'inReleaseSha256': digest(release), 'packageIndexSha256': digest(index)}
        assert seen[1].endswith('/by-hash/SHA256/' + digest(index))


@pytest.mark.parametrize('defect', ['missing', 'hash', 'path', 'name', 'version', 'oversized'])
def test_prepare_reports_only_safe_locked_package_mismatch(tmp_path, monkeypatch, capsys, defect):
    item = {'name': 'libstdc++6', 'version': '1:14.2.0-4ubuntu2~24.04.1', 'suite': 'noble-security',
            'architecture': 'amd64', 'archivePath': 'pool/main/g/gcc-14/libstdc++6_14_amd64.deb',
            'sha256': '1' * 64, 'roles': ['runtime']}
    if defect in ('name', 'version'):
        item[defect] += '\ninjected-line'
    elif defect == 'oversized':
        item['version'] = '1' * 300
    record = {'Filename': item['archivePath'], 'SHA256': item['sha256']}
    if defect == 'hash':
        record['SHA256'] = '2' * 64
    if defect == 'path':
        record['Filename'] = 'untrusted-path'
    key = (item['name'], item['version'], item['architecture'])
    records = {key: record} if defect in ('hash', 'path') else {}
    monkeypatch.setattr(noble, 'signed_records', lambda suite, root: (records, {}))
    monkeypatch.setattr(noble, 'get_package', lambda *args: pytest.fail('download before authentication'))
    with pytest.raises(ValueError) as refused:
        noble.prepare(fixture_lock([item]), tmp_path)
    captured = capsys.readouterr()
    assert not captured.out
    if defect in ('name', 'version', 'oversized'):
        assert not captured.err
        assert 'injected-line' not in str(refused.value)
    else:
        assert str(refused.value) == 'Exact package missing from signed Ubuntu index: libstdc++6'
        assert captured.err == 'base2-package-mismatch:libstdc++6 version=1:14.2.0-4ubuntu2~24.04.1\n'


def test_download_failure_discards_partial_transfer(tmp_path, monkeypatch):
    path = tmp_path / 'partial'

    def run(argv, *, check):
        assert check
        assert argv[argv.index('--proto') + 1] == '=https'
        assert argv[argv.index('--proto-redir') + 1] == '=https'
        path.write_bytes(b'partial')
        raise subprocess.CalledProcessError(22, argv)

    monkeypatch.setattr(noble, 'subprocess', SimpleNamespace(run=run, CalledProcessError=subprocess.CalledProcessError))
    with pytest.raises(OSError, match='archive transfer failed'):
        noble.get('https://archive.ubuntu.com/example', path)
    assert not path.exists()


def make_deb(directory, name, files):
    package = directory / ('package-' + name)
    control = package / 'DEBIAN/control'
    control.parent.mkdir(parents=True)
    control.write_text(
        f'Package: {name}\nVersion: 1\nArchitecture: amd64\nMaintainer: Fixture <fixture@example.invalid>\n'
        'Description: Local test package\n',
    )
    for relative, data in files.items():
        path = package / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    archive = directory / (name + '.deb')
    subprocess.run(['dpkg-deb', '--build', str(package), str(archive)], check=True, capture_output=True)
    return {'name': name, 'version': '1', 'architecture': 'amd64', 'suite': 'noble',
            'archivePath': f'pool/main/t/{name}/{name}_1_amd64.deb', 'sha256': noble.sha(archive),
            'roles': ['runtime']}


@pytest.mark.skipif(shutil.which('dpkg-deb') is None, reason='requires native package tool')
def test_offline_compose_verifies_packages_and_copies_only_approved_slice(tmp_path, monkeypatch):
    inputs = tmp_path / 'inputs'
    ordinary = make_deb(inputs, 'tiny', {'usr/share/tiny/payload': b'ordinary'})
    accepted = {name: name.encode() for name in noble.SET_PRIV_SLICE}
    sliced = make_deb(inputs, 'util-linux', {**accepted, 'usr/bin/unused': b'not needed'})
    sliced['files'] = list(accepted)
    build_only = {**ordinary, 'name': 'build-only', 'roles': ['build']}
    lock_file = tmp_path / 'lock.json'
    lock_file.write_text(json.dumps(fixture_lock([ordinary, sliced, build_only])))
    root = tmp_path / 'root'
    monkeypatch.setattr(sys, 'argv', [
        'noble', 'compose', str(lock_file), str(inputs), str(root),
    ])
    noble.main()
    assert (root / 'usr/share/tiny/payload').read_bytes() == b'ordinary'
    assert not (root / 'usr/bin/unused').exists()
    for path, payload in accepted.items():
        assert (root / path).read_bytes() == payload
    status = noble.stanzas((root / 'var/lib/dpkg/status').read_text())
    assert {row['Package'] for row in status} == {'tiny', 'util-linux'}
    assert all(row['Status'] == 'install ok installed' for row in status)
    proof = json.loads((root / 'usr/local/share/base2/native-slices.json').read_text())
    assert proof == {path: {'package': 'util-linux', 'sha256': digest(payload)} for path, payload in accepted.items()}
    with pytest.raises(ValueError, match='Offline .deb hash mismatch'):
        noble.compose(fixture_lock([{**ordinary, 'sha256': '0' * 64}]), inputs, tmp_path / 'wrong-hash')
    with pytest.raises(ValueError, match='Native package control mismatch'):
        noble.compose(fixture_lock([{**ordinary, 'version': '2'}]), inputs, tmp_path / 'wrong-control')
    missing_inputs = tmp_path / 'missing-inputs'
    missing = make_deb(missing_inputs, 'util-linux', {'usr/bin/unused': b'not the slice'})
    missing['files'] = list(accepted)
    with pytest.raises(ValueError, match='Package slice missing ordinary file'):
        noble.compose(fixture_lock([missing]), missing_inputs, tmp_path / 'missing-slice')


def test_builder_inventory_does_not_accept_wrong_installed_version(monkeypatch):
    def item(name, role):
        return {'name': name, 'version': '1', 'architecture': 'amd64', 'suite': 'noble',
                'archivePath': f'pool/main/t/{name}/{name}_1_amd64.deb', 'sha256': '0' * 64, 'roles': [role]}
    lock = fixture_lock([item('build-tool', 'build'), item('tiny', 'runtime'), item('libc6', 'runtime')])
    seen = []

    def query(argv, *, text):
        assert text and argv[0] == 'dpkg-query'
        seen.append(argv[-1])
        return '1\tinstall ok installed'

    monkeypatch.setattr(noble, 'subprocess', SimpleNamespace(check_output=query))
    noble.verify_builder(lock)
    assert seen == ['build-tool', 'libc6']
    monkeypatch.setattr(noble.subprocess, 'check_output', lambda *args, **kwargs: '0\tinstall ok installed')
    with pytest.raises(ValueError, match='Builder native version mismatch'):
        noble.verify_builder(lock)


def test_scanner_files_cli_preserves_control_and_binary_identity(tmp_path, monkeypatch):
    source, dest = tmp_path / 'source', tmp_path / 'provenance'
    source.mkdir()
    control = b'Package: clamav\nVersion: 1\n'
    (source / 'control').write_bytes(control)
    for original in build.SCANNER_FILES.values():
        path = source / original
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(original.encode())
    monkeypatch.setattr(sys, 'argv', [
        'build', 'scanner-files', '--source', str(source), '--destination', str(dest),
    ])
    build.main()
    assert (dest / 'control').read_bytes() == control
    assert json.loads((dest / 'files.json').read_text()) == {
        installed: digest(original.encode()) for installed, original in build.SCANNER_FILES.items()
    }
