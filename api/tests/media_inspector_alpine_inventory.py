"""Verify the Alpine inspector inventory and supplement, never replace, Syft."""
from collections import Counter
import hashlib
import importlib
import json
from pathlib import Path
import re
import subprocess
import sys

DIR = Path('/usr/local/share/base2')
BOM = DIR / 'alpine-native.bom.json'
RECIPE = '9b1cecbb806b505067733c767ceecf8107b16500fec115a50a8e40dd727db59f'
APK_DB = Path('/lib/apk/db/installed')


def digest(path):
    with path.open('rb') as fh:
        return hashlib.file_digest(fh, 'sha256').hexdigest()


def read(path):
    return json.loads(path.read_text())


def component(name, version, *, vendor=None, product=None, properties=None, apk=False):
    assert re.fullmatch(r'[a-zA-Z0-9_.+-]+', name)
    assert re.fullmatch(r'[a-zA-Z0-9_.+-]+', version)
    purl = (f'pkg:apk/alpine/{name}@{version}?arch=x86_64&distro=alpine-3.24' if apk
            else f'pkg:generic/{name}@{version}')
    item = {'name': name, 'version': version, 'type': 'library', 'bom-ref': purl, 'purl': purl}
    if vendor:
        item['cpe'] = f'cpe:2.3:a:{vendor}:{product or name}:{version}:*:*:*:*:*:*:*'
    item['properties'] = [{'name': key, 'value': value} for key, value in sorted((properties or {}).items())]
    return item


def apk_records(text):
    result = {}
    for block in text.strip().split('\n\n'):
        record = {row[0]: row[2:] for row in block.splitlines() if len(row) > 1 and row[1] == ':'}
        if 'P' not in record:
            continue
        assert 'V' in record and record['P'] not in result, 'Ambiguous installed native identity'
        result[record['P']] = record
    return result


def write():
    lock = read(DIR / 'media-inspector-alpine.lock.json')
    records = apk_records(APK_DB.read_text())
    assert {n: v['V'] for n, v in records.items()} == {v['name']: v['version'] for v in lock['apks']}
    assert records['setpriv']['o'] == 'util-linux'
    assert not Path('/var/lib/dpkg/status').exists()
    scanner = lock['clamav']
    for path, h in scanner['files'].items():
        assert digest(Path(path)) == h, f'Untrusted scanner file: {path}'
    actual = subprocess.check_output(['/usr/bin/clamscan', '--version'], text=True, timeout=10)
    assert actual.startswith(f"ClamAV {scanner['version']}/")
    versions_path = DIR / 'ffmpeg-versions.json'
    proof_path = DIR / 'ffmpeg-static-xml.json'
    parity = read(DIR / 'ffmpeg-codec-parity.json')
    versions = read(versions_path)
    assert parity['recipeSha256'] == RECIPE and len(parity['externalSwitches']) == 52
    assert parity['builderVersionsSha256'] == digest(versions_path)
    assert parity['staticXmlReceiptSha256'] == digest(proof_path)
    assert read(proof_path) == {'backend': 'libxml2', 'ffmpegNoExpatSymbols': True, 'ffprobeNoExpatSymbols': True}
    assert parity['fontSubtitle']['pixelsChanged'] > 100
    assert versions['ffmpeg'] == '9.0.3' and versions['openssl'] == '3.5.10'
    assert versions['fontconfig'] == '2.17.1' and versions['libxml2'] == '2.13.9'
    assert 'expat' not in versions
    for label in ('ffmpeg', 'ffprobe'):
        path = Path('/usr/bin') / label
        assert parity['binaries'][label]['sha256'] == digest(path)
    from cryptography.hazmat.backends.openssl.backend import backend
    from cryptography import __version__
    bundled = lock['wheelOpenSSL']
    assert __version__ == bundled['parentVersion']
    assert backend.openssl_version_text().split()[1] == bundled['version']
    wheel_module = importlib.import_module('cryptography.hazmat.bindings._rust')
    wheel_elf = Path(wheel_module.__file__)
    ffmpeg_ref = {'base2:ffmpeg:versionsSha256': digest(versions_path),
                  'base2:ffmpeg:recipeSha256': RECIPE,
                  'base2:ffmpeg:sha256': parity['binaries']['ffmpeg']['sha256'],
                  'base2:ffprobe:sha256': parity['binaries']['ffprobe']['sha256']}
    components = [
        component('clamav', scanner['version'], vendor='clamav', properties={
            'base2:source:ociManifest': scanner['registryManifest'],
            **{f'base2:sha256:{p}': d for p, d in scanner['files'].items()},
        }),
        component('libxml2', scanner['libxml2']['version'], vendor='xmlsoft', properties={
            'base2:source:sha256': scanner['libxml2']['sha256'],
            'base2:sha256:/usr/lib/libxml2.so.16': scanner['files']['/usr/lib/libxml2.so.16'],
        }),
        component('libxml2-static', '2.13.9-r5', apk=True, properties={
            **ffmpeg_ref, 'base2:origin': 'libxml2',
            'base2:source:lockedApkSha256': '05e930b7da1829f5ae58f7f88f8876a48a7b7d2160ab4df09abe8eab0b9088d6',
        }),
        component('libxml2', '2.13.9-r5', apk=True, properties={
            **ffmpeg_ref, 'base2:source:role': 'Alpine source package of statically linked libxml2',
        }),
        component('openssl', bundled['version'], vendor='openssl', properties={
            'base2:source:embeddedIn': f"cryptography@{__version__}",
            'base2:source:lockedWheelSha256': bundled['wheelSha256'],
            'base2:source:executedElfSha256': digest(wheel_elf),
        }),
    ]
    cpes = {
        'ffmpeg': ('ffmpeg', 'ffmpeg'), 'openssl': ('openssl', 'openssl'),
        'libfreetype': ('freetype', 'freetype'), 'fontconfig': ('freedesktop', 'fontconfig'),
        'librsvg': ('gnome', 'librsvg'), 'libaom': ('aomedia', 'aomedia'),
        'libass': ('libass_project', 'libass'), 'libdav1d': ('videolan', 'dav1d'),
        'libopus': ('xiph', 'opus'), 'libvpx': ('webmproject', 'libvpx'),
        'libwebp': ('google', 'libwebp'), 'libzimg': ('sekrit-twc', 'zimg'),
        'libssh': ('libssh', 'libssh'), 'libpng': ('libpng', 'libpng'),
        'libjxl': ('jpeg', 'jpeg_xl_reference_implementation'), 'libzmq': ('zeromq', 'libzmq'),
    }
    for name, version in sorted(versions.items()):
        if name in {'fontconfig_xml_backend', 'libxml2'} or not version:
            continue
        vendor, product = cpes.get(name, (None, None))
        components.append(component(name, version, vendor=vendor, product=product, properties=ffmpeg_ref))
    assert len(components) > 45 and len({c['purl'] for c in components}) == len(components)
    BOM.write_text(json.dumps({'bomFormat': 'CycloneDX', 'specVersion': '1.6', 'version': 1,
                               'components': components}, sort_keys=True) + '\n')


def identity(item):
    return (item.get('name'), item.get('version'), item.get('purl'), item.get('type'))


def verify(raw_path, enriched_path, supplemental_path, lock_path):
    raw, enriched, supplemental, lock = map(read, (raw_path, enriched_path, supplemental_path, lock_path))
    assert raw['components'], 'Original runtime SBOM is empty'
    assert not Counter(map(identity, raw['components'])) - Counter(map(identity, enriched['components']))
    components = enriched['components']
    for pkg in lock['apks']:
        assert any(item.get('name') == pkg['name'] and item.get('version') == pkg['version']
                   and item.get('purl', '').startswith('pkg:apk/alpine/') for item in components), pkg['name']
    assert any(item.get('version') == lock['pythonVersion']
               and re.fullmatch(r'(?i)(cpython|python(?:3(?:\.15)?)?)', item.get('name', ''))
               for item in components), 'Missing actual CPython identity'
    assert not any(item.get('purl', '').startswith('pkg:deb/ubuntu/') and
                   item.get('name', '') in {'libc6', 'libexpat1'} for item in components)
    assert not any(re.match(r'^(?:lib)?expat(?:$|-|[0-9])|^pyexpat', item.get('name', '')) for item in components)
    extras = {item.get('purl') for item in supplemental['components']}
    assert len(extras) > 45
    assert extras <= {item.get('purl') for item in components}
    assert any(item.get('type') == 'file' and item.get('name') == str(BOM) and
               {'alg': 'SHA-256', 'content': digest(supplemental_path)} in item.get('hashes', [])
               for item in components), 'Supplemental provenance file is not bound'
    print(f'Preserved raw inventory, locked ALPINE APKs and {len(extras)} source-identified native components')


if __name__ == '__main__':
    action, *args = sys.argv[1:]
    if action == 'write' and not args:
        write()
    elif action == 'verify' and len(args) == 4:
        verify(*(Path(arg) for arg in args))
    else:
        raise SystemExit('Expected write or verify with four paths')
