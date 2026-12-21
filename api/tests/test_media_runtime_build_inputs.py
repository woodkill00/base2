"""Regressions for native build inputs and truthful imported scanner evidence."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from unittest.mock import patch

import pytest

from api.tests import media_inspector_build_inputs as build
from api.tests import media_inspector_noble_inputs as noble


_PROFILE_CLAUSE = re.compile(r"\b(ffmpeg|mediainfo)\)\s+apk add --no-cache (.*?)\s*;;")
_EXPECTED_ALPINE_PROFILES = ("ffmpeg", "mediainfo")


def _assert_alpine_profile_libffi_pins(recipe: str, expected_pin: str) -> None:
    # Match only the native-build apk command in each mutually exclusive
    # profile. A correct pin in the other profile must never mask this one.
    native_build = recipe.split("FROM foundation-builder AS native-build\n")[1].split("\nFROM ", 1)[0]
    logical_stage = native_build.replace(chr(92) + "\n", " ")
    case = logical_stage.split('RUN case "$BASE2_MEDIA_INSPECTOR_PROFILE" in ', 1)[1].split(" esac", 1)[0]
    clauses = _PROFILE_CLAUSE.findall(case)
    assert tuple(name for name, _ in clauses) == _EXPECTED_ALPINE_PROFILES
    for profile, packages in clauses:
        pins = [token for token in packages.split() if token.startswith("libffi-dev")]
        assert pins == [expected_pin], f"unexpected libffi-dev pin in {profile}"


@pytest.mark.parametrize("profile", _EXPECTED_ALPINE_PROFILES)
@pytest.mark.parametrize("replacement", ("", "libffi-dev", "libffi-dev=3.8.2-r0"))
def test_alpine_libffi_rejects_one_incorrect_profile(profile, replacement):
    root = Path(__file__).resolve().parents[1]
    recipe = (root / 'Dockerfile.media-inspector-alpine').read_text()
    expected = 'libffi-dev=3.8.3-r0'
    start = recipe.index(f"{profile}) apk add --no-cache")
    end = recipe.index(";;", start)
    chunk = recipe[start:end]
    assert chunk.count(expected) == 1
    bad = recipe[:start] + chunk.replace(expected, replacement) + recipe[end:]
    with pytest.raises(AssertionError, match=f"unexpected libffi-dev pin in {profile}"):
        _assert_alpine_profile_libffi_pins(bad, expected)


def test_alpine_libffi_build_runtime_and_linked_inventory_agree(tmp_path):
    from api.tests import media_inspector_alpine_inputs as inputs
    from api.tests import media_inspector_alpine_inventory as inventory

    root = Path(__file__).resolve().parents[1]
    lock = json.loads((root / 'media-inspector-alpine.lock.json').read_text())
    package, = [row for row, _ in inputs.entries(lock) if row['name'] == 'libffi']
    assert package['version'] == '3.8.3-r0'
    assert package['sha256'] == 'b20cb6ad84888133688e3b90e3bf10dcb11d2264e74465bcda9b728f2ffacbe4'
    expected_pin = f"libffi-dev={package['version']}"
    production = (root / 'Dockerfile.media-inspector-alpine').read_text()
    _assert_alpine_profile_libffi_pins(production, expected_pin)
    trial = (root / 'Dockerfile.media-inspector-alpine-runtime-trial').read_text()
    trial_pins = [token for token in trial.split() if token.startswith('libffi-dev')]
    assert trial_pins == [expected_pin]

    linked = [{'name': name} for name in (
        'ffmpeg', 'openssl', 'fontconfig', 'librsvg', 'cairo', 'pango', 'glib', 'libxml2')]
    linked.append({'name': 'freetype', 'sourcePatch': 'f3ca71c9900fe860849b3163a6e2c1e765b291d9'})
    ledger = tmp_path / 'linked.json'
    for version in (package['version'], '3.8.2-r0'):
        ffi = {'name': 'libffi', 'version': version, 'purl': f'pkg:apk/alpine/libffi@{version}'}
        ledger.write_text(json.dumps({'coverageComplete': True, 'linked': [*linked, ffi], 'unresolved': []}))
        if version == package['version']:
            inventory.require_link_coverage(ledger)
        else:
            with pytest.raises(AssertionError, match='Unexpected source for linked libffi'):
                inventory.require_link_coverage(ledger)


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
    assert {'libexpat1', 'libexpat1-dev'}.isdisjoint(item['name'] for item in noble.check(lock))
    assert 'util-linux' not in {item['name'] for item in runtime}
    assert lock['setpriv']['version'] == '2.42.4'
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
