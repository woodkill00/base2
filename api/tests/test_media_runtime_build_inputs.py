"""Regressions for native build inputs and truthful imported scanner evidence."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from unittest.mock import patch

import pytest

from api.tests import media_inspector_build_inputs as build
from api.tests import media_inspector_noble_inputs as noble


def test_download_rejects_hash_mismatch(tmp_path):
    with patch.object(build.urllib.request, 'urlopen') as request:
        request.return_value.__enter__.return_value.read.return_value = b'wrong'
        with pytest.raises(ValueError, match='digest'):
            build.download_verified('https://example.invalid/source', '0' * 64, tmp_path / 'out')
    assert not (tmp_path / 'out').exists()


def test_download_accepts_exact_bytes(tmp_path):
    payload = b'verified fixture'
    with patch.object(build.urllib.request, 'urlopen') as request:
        request.return_value.__enter__.return_value.read.return_value = payload
        build.download_verified('https://example.invalid/source', hashlib.sha256(payload).hexdigest(), tmp_path / 'out')
    assert (tmp_path / 'out').read_bytes() == payload


def scanner_fixture(tmp_path):
    files = {name: name.encode() for name in build.SCANNER_FILES}
    evidence = {}
    for name, payload in files.items():
        path = tmp_path / name.lstrip('/')
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)
        evidence[name] = hashlib.sha256(payload).hexdigest()
    provenance = tmp_path / 'usr/local/share/base2/clamav'
    provenance.mkdir(parents=True)
    (provenance / 'control').write_text('Package: clamav\nVersion: 1.5.5-1\n')
    (provenance / 'files.json').write_text(json.dumps(evidence))
    return {'clamav': {'version': '1.5.5', 'packageVersion': '1.5.5-1',
                       'url': 'https://www.clamav.net/downloads/production/clamav-1.5.5.linux.x86_64.deb',
                       'sha256': 'a' * 64}}, provenance


def test_scanner_bom_keeps_upstream_identity_original_control_and_file_hashes(tmp_path):
    lock, provenance = scanner_fixture(tmp_path)
    with patch.object(build.subprocess, 'check_output', return_value=b'ClamAV 1.5.5/28111/test\n'):
        bom = build.scanner_bom(lock, root=tmp_path)
    upstream, archive = bom['components']
    assert upstream['purl'] == 'pkg:generic/clamav@1.5.5'
    assert upstream['cpe'] == 'cpe:2.3:a:clamav:clamav:1.5.5:*:*:*:*:*:*:*'
    assert archive['hashes'] == [{'alg': 'SHA-256', 'content': 'a' * 64}]
    assert archive['version'] == '1.5.5-1'
    properties = {item['name']: item['value'] for item in upstream['properties']}
    for name, digest in json.loads((provenance / 'files.json').read_text()).items():
        assert properties[f'base2:file:sha256:{name}'] == digest
    assert properties['base2:source:controlSha256'] == hashlib.sha256((provenance / 'control').read_bytes()).hexdigest()


@pytest.mark.parametrize('defect', ('binary', 'version', 'control'))
def test_scanner_bom_rejects_unbound_payload_or_false_version(tmp_path, defect):
    lock, provenance = scanner_fixture(tmp_path)
    version = b'ClamAV 1.5.5\n'
    if defect == 'binary':
        (tmp_path / 'usr/bin/clamscan').write_bytes(b'changed')
    elif defect == 'version':
        version = b'ClamAV 1.5.2\n'
    else:
        (provenance / 'control').write_text('Package: clamav\nVersion: 1.5.2-1\n')
    with patch.object(build.subprocess, 'check_output', return_value=version), pytest.raises(ValueError):
        build.scanner_bom(lock, root=tmp_path)


def test_runtime_lock_uses_verified_noble_and_no_build_tool_payloads():
    root = Path(__file__).resolve().parents[1]
    lock = json.loads((root / 'media-inspector-runtime.lock.json').read_text())
    runtime = [item for item in noble.check(lock) if 'runtime' in item['roles']]
    assert not any(item['name'].startswith(('python', 'apt', 'dpkg', 'busybox')) for item in runtime)
    assert next(item for item in runtime if item['name'] == 'libexpat1')['version'] == '2.6.1-2ubuntu0.8'
    assert next(item for item in runtime if item['name'] == 'util-linux')['files'] == noble.SET_PRIV_SLICE
    assert lock['patches'] == []


def test_python_file_manifest_binds_source_patches_and_actual_interpreter(tmp_path):
    executable = tmp_path / 'usr/local/bin/python3.15'
    executable.parent.mkdir(parents=True)
    executable.write_bytes(b'compiled fixture')
    destination = tmp_path / 'manifest.json'
    lock = {'pythonVersion': '3.15.2', 'source': {'sha256': 'a' * 64}, 'patches': [{'sha256': 'b' * 64}]}
    build.record_python_files(lock, tmp_path, destination)
    manifest = json.loads(destination.read_text())
    assert manifest['source'] == lock['source'] and manifest['patches'] == lock['patches']
    assert manifest['files'] == {'usr/local/bin/python3.15': hashlib.sha256(b'compiled fixture').hexdigest()}


def test_python_file_manifest_rejects_missing_interpreter(tmp_path):
    with pytest.raises(ValueError, match='interpreter'):
        build.record_python_files({}, tmp_path, tmp_path / 'manifest.json')


@pytest.mark.parametrize('defect', ('missing-record', 'wrong-index-hash', 'wrong-bytes', None))
def test_noble_package_preparation_requires_exact_signed_record(tmp_path, defect):
    blob = b'fixture package'
    digest = hashlib.sha256(blob).hexdigest()
    entry = {'name': 'fixture', 'version': '1.0', 'architecture': 'amd64',
             'suite': 'noble-security', 'archivePath': 'pool/main/f/fixture/fixture_1.0_amd64.deb',
             'sha256': digest, 'roles': ['runtime']}
    lock = {'platform': 'linux/amd64', 'repository': {'suite': 'noble', 'signer': noble.ARCHIVE_KEY},
            'debs': [entry]}
    records = {('fixture', '1.0', 'amd64'): {'Filename': entry['archivePath'],
               'SHA256': digest if defect != 'wrong-index-hash' else 'a' * 64}}
    if defect == 'missing-record':
        records = {}
    def get(_url, path):
        path.write_bytes(blob if defect != 'wrong-bytes' else b'other')
    with patch.object(noble, 'signed_records', return_value=(records, {'inReleaseSha256': 'b' * 64})), \
            patch.object(noble, 'get', side_effect=get) as download:
        if defect:
            with pytest.raises(ValueError, match='missing from signed|Invalid .deb'):
                noble.prepare(lock, tmp_path)
            if defect != 'wrong-bytes':
                download.assert_not_called()
        else:
            noble.prepare(lock, tmp_path)
            assert (tmp_path / 'fixture.deb').read_bytes() == blob
            assert json.loads((tmp_path / 'repository-evidence.json').read_text())['archiveSigner'] == noble.ARCHIVE_KEY


def test_native_package_transfer_uses_only_official_mirror_on_http_failure(tmp_path):
    path = 'pool/main/g/glibc/libc6-dev_fixture_amd64.deb'
    destination = tmp_path / 'package.deb'
    with patch.object(noble, 'get', side_effect=[OSError('unavailable'), None]) as transfer:
        noble.get_package('noble-security', path, destination)
    assert [call.args for call in transfer.call_args_list] == [
        (f'https://security.ubuntu.com/ubuntu/{path}', destination),
        (f'https://archive.ubuntu.com/ubuntu/{path}', destination),
    ]
