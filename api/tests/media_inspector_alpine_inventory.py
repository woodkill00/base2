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
RECIPE = '54dd164c0c41e3ab5fee306d48ee398433b421be9ce543908f4de8a2c72bdfbb'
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
    from cryptography.hazmat.backends.openssl.backend import backend
    from cryptography import __version__
    bundled = lock['wheelOpenSSL']
    assert __version__ == bundled['parentVersion']
    assert backend.openssl_version_text().split()[1] == bundled['version']
    wheel_module = importlib.import_module('cryptography.hazmat.bindings._rust')
    wheel_elf = Path(wheel_module.__file__)
    components = [
        component('clamav', scanner['version'], vendor='clamav', properties={
            'base2:source:ociManifest': scanner['registryManifest'],
            **{f'base2:sha256:{p}': d for p, d in scanner['files'].items()},
        }),
        component('libxml2', scanner['libxml2']['version'], vendor='xmlsoft', properties={
            'base2:source:sha256': scanner['libxml2']['sha256'],
            'base2:sha256:/usr/lib/libxml2.so.16': scanner['files']['/usr/lib/libxml2.so.16'],
        }),
        component('openssl', bundled['version'], vendor='openssl', properties={
            'base2:source:embeddedIn': f"cryptography@{__version__}",
            'base2:source:lockedWheelSha256': bundled['wheelSha256'],
            'base2:source:executedElfSha256': digest(wheel_elf),
        }),
    ]
    if 'mediaInfo' in lock:
        mediainfo_components(lock, records, components)
    else:
        ffmpeg_components(components)
    assert len({c['purl'] for c in components}) == len(components)
    BOM.write_text(json.dumps({'bomFormat': 'CycloneDX', 'specVersion': '1.6', 'version': 1,
                               'components': components}, sort_keys=True) + '\n')


def ffmpeg_components(components):
    versions_path = DIR / 'ffmpeg-versions.json'
    proof_path = DIR / 'ffmpeg-static-xml.json'
    parity = read(DIR / 'ffmpeg-codec-parity.json')
    versions = read(versions_path)
    assert parity['recipeSha256'] == RECIPE and len(parity['externalSwitches']) == 52
    assert parity['builderVersionsSha256'] == digest(versions_path)
    assert parity['staticXmlReceiptSha256'] == digest(proof_path)
    assert read(proof_path) == {'backend': 'libxml2', 'ffmpegNoExpatSymbols': True, 'ffprobeNoExpatSymbols': True}
    assert parity['fontSubtitle']['pixelsChanged'] > 100
    assert versions['ffmpeg'] == '9.1' and versions['openssl'] == '3.5.10'
    assert versions['fontconfig'] == '2.17.1' and versions['libxml2'] == '2.13.9'
    assert 'expat' not in versions
    for label in ('ffmpeg', 'ffprobe'):
        path = Path('/usr/bin') / label
        assert parity['binaries'][label]['sha256'] == digest(path)
    ffmpeg_ref = {'base2:ffmpeg:versionsSha256': digest(versions_path),
                  'base2:ffmpeg:recipeSha256': RECIPE,
                  'base2:ffmpeg:sha256': parity['binaries']['ffmpeg']['sha256'],
                  'base2:ffprobe:sha256': parity['binaries']['ffprobe']['sha256']}
    components[-1:-1] = [
        component('libxml2-static', '2.13.9-r5', apk=True, properties={
            **ffmpeg_ref, 'base2:origin': 'libxml2',
            'base2:source:lockedApkSha256': '05e930b7da1829f5ae58f7f88f8876a48a7b7d2160ab4df09abe8eab0b9088d6',
        }),
        component('libxml2', '2.13.9-r5', apk=True, properties={
            **ffmpeg_ref, 'base2:source:role': 'Alpine source package of statically linked libxml2',
        }),
    ]
    cpes = {
        'ffmpeg': ('ffmpeg', 'ffmpeg'), 'openssl': ('openssl', 'openssl'),
        'freetype': ('freetype', 'freetype'), 'fontconfig': ('freedesktop', 'fontconfig'),
        'librsvg': ('gnome', 'librsvg'), 'libaom': ('aomedia', 'aomedia'),
        'libass': ('libass_project', 'libass'), 'libdav1d': ('videolan', 'dav1d'),
        'libopus': ('xiph', 'opus'), 'libvpx': ('webmproject', 'libvpx'),
        'libwebp': ('google', 'libwebp'), 'libzimg': ('sekrit-twc', 'zimg'),
        'libssh': ('libssh', 'libssh'), 'libpng': ('libpng', 'libpng'),
        'libjxl': ('jpeg', 'jpeg_xl_reference_implementation'), 'libzmq': ('zeromq', 'libzmq'),
    }
    ledger_path = DIR / 'ffmpeg-linked-origins.json'
    assert parity['linkedOriginsSha256'] == digest(ledger_path)
    assert 120 <= parity['svgText']['redPixels'] <= 1400
    ledger = read(ledger_path)
    assert ledger['schemaVersion'] == 1
    assert bool(ledger['coverageComplete']) == (not ledger['unresolved'])
    rows = {}
    for row in ledger['linked']:
        name, version, purl = (row[key] for key in ('name', 'version', 'purl'))
        assert row['binary'] in {'ffmpeg', 'ffprobe'}
        assert re.fullmatch('[0-9a-f]{64}', row['archiveSha256'])
        assert isinstance(row['members'], int) and row['members'] > 0
        rows.setdefault((name, version, purl), []).append(row)

    for (name, version, purl), records in sorted(rows.items()):
        props = dict(ffmpeg_ref)
        for row in records:
            key = f"{row['binary']}:{row['archive']}:{row['archiveSha256']}"
            props[f'base2:link:{key}'] = str(row['members'])
            if 'sourcePatch' in row:
                props['base2:source:patch'] = row['sourcePatch']
            if 'sourceRevision' in row:
                props['base2:source:revision'] = row['sourceRevision']
        apk = purl.startswith('pkg:apk/alpine/')
        vendor, product = (None, None) if apk else cpes.get(name, (None, None))
        item = component(name, version, vendor=vendor, product=product, apk=apk, properties=props)
        assert item['purl'] == purl, 'Unexpected source identity'
        same = next((x for x in components if x['purl'] == purl), None)
        if same:
            same['properties'].extend(z for z in item['properties'] if z not in same['properties'])
        else:
            components.append(item)


def opus_batch_properties(row):
    assert row['name'] == 'base2-mediainfo-opus-batch' and row['version'] == '1'
    assert row['libraryPath'] == '/usr/lib/base2-mediainfo-opus-batch.so'
    assert type(row['libraryBytes']) is int and row['libraryBytes'] == 13560
    assert re.fullmatch('[0-9a-f]{64}', row['librarySha256'])
    assert re.fullmatch('[0-9a-f]{64}', row['sourceSha256'])
    assert set(row['toolchainElf']) == {
        '/usr/bin/gcc', '/usr/libexec/gcc/x86_64-alpine-linux-musl/15.2.0/cc1',
        '/usr/bin/as', '/usr/bin/ld',
    }
    assert all(re.fullmatch('[0-9a-f]{64}', value) for value in row['toolchainElf'].values())
    return {
        'base2:source:sha256': row['sourceSha256'],
        f"base2:sha256:{row['libraryPath']}": row['librarySha256'],
        **{f'base2:source:toolchainElf:{path}': sha for path, sha in row['toolchainElf'].items()},
    }


def opus_batch_component(lock):
    from api.services.media_inspector_opus import BATCH_LIBRARY, BATCH_SHA256, BATCH_BYTES
    row = lock['opusBatch']
    properties = opus_batch_properties(row)
    helper = Path(row['libraryPath'])
    assert helper == BATCH_LIBRARY
    assert row['librarySha256'] == BATCH_SHA256 and row['libraryBytes'] == BATCH_BYTES
    assert helper.is_file() and not helper.is_symlink()
    assert helper.stat().st_mode & 0o7777 == 0o555
    assert helper.stat().st_size == BATCH_BYTES and digest(helper) == BATCH_SHA256
    return component(row['name'], row['version'], properties=properties)


def mediainfo_components(lock, records, components):
    pinned = lock['mediaInfo']
    assert lock['release'] == '3.25.1'
    assert pinned == {
        'name': 'libmediainfo', 'version': '26.10-r1', 'libraryPath': '/usr/lib/libmediainfo.so.0',
        'librarySha256': '51790f10e1d42ee58e291b6ad45469635bac5b4d9f3ca669c9e9b2c1edd4b159',
    }
    assert records[pinned['name']]['V'] == pinned['version']
    distro_release = Path('/etc/alpine-release').read_text().strip()
    assert distro_release == lock['release']
    lib = Path(pinned['libraryPath'])
    assert lib.resolve(strict=True).parent == Path('/usr/lib')
    assert lib.is_file()
    lib_sha = digest(lib)
    assert lib_sha == pinned['librarySha256'], 'Unexpected MediaInfo library payload'
    for root in (Path('/usr/bin'), Path('/usr/local/bin'), Path('/usr/lib'), Path('/usr/local/lib')):
        for pattern in ('ffmpeg*', 'ffprobe*', 'libavcodec*', 'libavformat*', 'libavutil*',
                        'libavfilter*', 'libavdevice*', 'libswresample*', 'libswscale*'):
            assert not list(root.glob(pattern)), f'Unexpected FFmpeg artifact: {root}/{pattern}'
    assert not list(DIR.glob('ffmpeg-*.json'))
    apk = next(row for row in lock['apks'] if row['name'] == pinned['name'])
    version = pinned['version'].rsplit('-r', 1)[0]
    components.append(component('mediainfo', version, vendor='mediaarea', properties={
        'base2:source:distributionPackage': f"libmediainfo@{pinned['version']}",
        'base2:source:lockedApkSha256': apk['sha256'],
        f'base2:sha256:{lib}': lib_sha,
    }))
    audio = {name: records[name]['V'] for name in ('libflac', 'libogg', 'libvorbis', 'opus', 'opusfile')}
    expected_audio = {'libflac': '1.5.0-r0', 'libogg': '1.3.6-r0', 'libvorbis': '1.3.7-r2',
                      'opus': '1.6.1-r0', 'opusfile': '0.12-r6'}
    assert audio == expected_audio, 'Unexpected native Ogg package closure'
    assert not any(name.endswith('-dev') for name in records), 'Builder headers in runtime'
    helper = Path('/usr/bin/base2-mediainfo-vorbis-timeline')
    assert helper.is_file() and not helper.is_symlink()
    assert helper.stat().st_mode & 0o7777 == 0o755
    elf_names = {'libFLAC.so.14', 'libogg.so.0', 'libvorbis.so.0', 'libvorbisfile.so.3', 'libopus.so.0', 'libopusfile.so.0'}
    assert set(lock['audioRuntimeElf']) == {f'/usr/lib/{name}' for name in elf_names}
    for name, sha256 in lock['audioRuntimeElf'].items():
        elf = Path(name)
        assert elf.is_file() and elf.resolve(strict=True).parent == Path('/usr/lib')
        assert digest(elf) == sha256, f'Unexpected signed audio runtime ELF: {elf}'
    components.append(component('flac', '1.5.0', vendor='xiph', properties={
        'base2:source:distributionPackage': 'libflac@1.5.0-r0',
        'base2:sha256:/usr/lib/libFLAC.so.14': lock['audioRuntimeElf']['/usr/lib/libFLAC.so.14'],
    }))
    components.append(component('base2-mediainfo-vorbis-timeline', '1', properties={
        'base2:sha256:/usr/bin/base2-mediainfo-vorbis-timeline': digest(helper),
    }))
    components.append(opus_batch_component(lock))
    webm_expected = {'libebml': '1.4.7-r0', 'libmatroska': '1.7.2-r0'}
    assert all(records[name]['V'] == version for name, version in webm_expected.items())
    assert set(lock['webmRuntimeElf']) == {'/usr/lib/libebml.so.5', '/usr/lib/libmatroska.so.7'}
    for name, sha256 in lock['webmRuntimeElf'].items():
        elf = Path(name)
        assert elf.is_file() and elf.resolve(strict=True).parent == Path('/usr/lib')
        assert digest(elf) == sha256, f'Unexpected signed WebM runtime ELF: {elf}'
    webm_helper = Path('/usr/bin/base2-mediainfo-webm-timeline')
    assert webm_helper.is_file() and not webm_helper.is_symlink() and webm_helper.stat().st_mode & 0o7777 == 0o755
    components.append(component('base2-mediainfo-webm-timeline', '1', properties={
        'base2:sha256:/usr/bin/base2-mediainfo-webm-timeline': digest(webm_helper),
    }))
    audio_coverage = {'schemaVersion': 1, 'profile': 'mediainfo-ogg-inputs',
                      'apkVersions': audio, 'helperSha256': digest(helper),
                      'opusBatch': lock['opusBatch'],
                      'elfSha256': lock['audioRuntimeElf'],
                      'durationPolicy': 'measured-separately-by-upload-acceptance'}
    (DIR / 'mediainfo-ogg-inputs.json').write_text(json.dumps(audio_coverage, sort_keys=True) + '\n')
    coverage = {'schemaVersion': 1, 'profile': 'mediainfo', 'alpineRelease': distro_release,
                'apkCount': len(records), 'library': {'path': str(lib), 'sha256': lib_sha,
                'package': pinned['name'], 'version': pinned['version'], 'apkSha256': apk['sha256']},
                'webmTimeline': {'apkVersions': webm_expected, 'helperSha256': digest(webm_helper),
                                 'elfSha256': lock['webmRuntimeElf']},
                'ffmpegArtifactsAbsent': True}
    (DIR / 'mediainfo-coverage.json').write_text(json.dumps(coverage, sort_keys=True) + '\n')


def identity(item):
    return (item.get('name'), item.get('version'), item.get('purl'), item.get('type'))


def verify_opus_batch_provenance(supplemental, components, lock):
    # Syft's SBOM cataloger preserves package identity and source location,
    # not arbitrary CycloneDX properties. Verify the exact locked properties
    # in the supplemental SBOM itself; verify the enriched package came from
    # that file. verify() also requires the supplemental file's SHA-256 binding.
    row = lock['opusBatch']
    expected_properties = opus_batch_properties(row)
    name, version = row['name'], row['version']
    purl = f'pkg:generic/{name}@{version}'
    expected_identity = (name, version, purl, 'library')

    source = [item for item in supplemental
              if item.get('purl') == purl or item.get('name') == name]
    assert len(source) == 1 and identity(source[0]) == expected_identity, (
        'Missing or ambiguous supplemental Opus batch helper')
    assert source[0].get('bom-ref') == purl, 'Unexpected supplemental Opus batch reference'
    props = source[0].get('properties')
    assert type(props) is list and len(props) == len(expected_properties), (
        'Unexpected Opus batch helper provenance')
    actual = {}
    for prop in props:
        assert (type(prop) is dict and set(prop) == {'name', 'value'}
                and type(prop['name']) is str and type(prop['value']) is str
                and prop['name'] not in actual), 'Duplicate or malformed Opus batch provenance'
        actual[prop['name']] = prop['value']
    assert actual == expected_properties, 'Unexpected Opus batch helper provenance'

    imported = [item for item in components
                if item.get('purl') == purl or item.get('name') == name]
    assert len(imported) == 1 and identity(imported[0]) == expected_identity, (
        'Missing or ambiguous source-identified Opus batch helper')
    imported_props = imported[0].get('properties')
    assert type(imported_props) is list and all(
        type(prop) is dict and type(prop.get('name')) is str and type(prop.get('value')) is str
        for prop in imported_props), 'Malformed imported Opus batch metadata'
    found_by = [prop['value'] for prop in imported_props if prop['name'] == 'syft:package:foundBy']
    assert found_by == ['sbom-cataloger'], 'Unexpected Opus batch cataloger'
    locations = [(prop['name'], prop['value']) for prop in imported_props
                 if re.fullmatch(r'syft:location:[0-9]+:path', prop['name'])]
    assert locations == [('syft:location:0:path', str(BOM))], 'Unexpected Opus batch SBOM location'


def verify(raw_path, enriched_path, supplemental_path, lock_path):
    raw, enriched, supplemental, lock = map(read, (raw_path, enriched_path, supplemental_path, lock_path))
    assert raw['components'], 'Original runtime SBOM is empty'
    assert not Counter(map(identity, raw['components'])) - Counter(map(identity, enriched['components']))
    components = enriched['components']
    for pkg in lock['apks']:
        assert any(item.get('name') == pkg['name'] and item.get('version') == pkg['version']
                   and item.get('purl', '').startswith('pkg:apk/alpine/') for item in components), pkg['name']
    if 'mediaInfo' in lock:
        version = lock['mediaInfo']['version'].rsplit('-r', 1)[0]
        exact = [item for item in components if item.get('purl') == f'pkg:generic/mediainfo@{version}']
        assert len(exact) == 1 and exact[0].get('cpe') == (
            f'cpe:2.3:a:mediaarea:mediainfo:{version}:*:*:*:*:*:*:*'), 'Missing MediaInfo NVD identity'
        verify_opus_batch_provenance(supplemental['components'], components, lock)
        assert not any(re.fullmatch(r'(?:ffmpeg|ffprobe|libav(?:codec|format|util|filter|device)|libsw(?:resample|scale))(?:[-0-9.]*)',
                                   item.get('name', ''), re.I) for item in components), 'FFmpeg remains in MediaInfo SBOM'
    assert any(item.get('version') == lock['pythonVersion']
               and re.fullmatch(r'(?i)(cpython|python(?:3(?:\.15)?)?)', item.get('name', ''))
               for item in components), 'Missing actual CPython identity'
    assert not any(item.get('purl', '').startswith('pkg:deb/ubuntu/') and
                   item.get('name', '') in {'libc6', 'libexpat1'} for item in components)
    assert not any(re.match(r'^(?:lib)?expat(?:$|-|[0-9])|^pyexpat', item.get('name', '')) for item in components)
    extras = {item.get('purl') for item in supplemental['components']}
    assert extras, 'No positively identified native components supplied'
    assert extras <= {item.get('purl') for item in components}
    assert any(item.get('type') == 'file' and item.get('name') == str(BOM) and
               {'alg': 'SHA-256', 'content': digest(supplemental_path)} in item.get('hashes', [])
               for item in components), 'Supplemental provenance file is not bound'
    print(f'Preserved raw inventory, locked ALPINE APKs and {len(extras)} source-identified native components')


def require_link_coverage(path):
    ledger = read(path)
    required = {'ffmpeg', 'openssl', 'fontconfig', 'freetype', 'librsvg',
                'cairo', 'pango', 'glib', 'libxml2'}
    names = {row['name'] for row in ledger['linked']}
    missing = sorted(required - names)
    unknown = sorted({row['archive'] for row in ledger['unresolved']})
    assert ledger['coverageComplete'] and not missing and not unknown, (
        f'Incomplete archive provenance: missing {missing}; unresolved {unknown}')
    replacements = {'pcre2': '10.49-r0', 'libffi': '3.8.3-r0', 'pixman': '0.46.4-r0'}
    for row in ledger['linked']:
        if row['name'] in replacements:
            assert row['version'] == replacements[row['name']] and row['purl'].startswith('pkg:apk/alpine/'), (
                f"Unexpected source for linked {row['name']}")
    fixes = {row.get('sourcePatch') for row in ledger['linked'] if row['name'] == 'freetype'}
    assert fixes == {'f3ca71c9900fe860849b3163a6e2c1e765b291d9'}, 'Unexpected linked FreeType patch'
    print('Verified known font and media source identities against the shipped binaries')


if __name__ == '__main__':
    action, *args = sys.argv[1:]
    if action == 'write' and not args:
        write()
    elif action == 'verify' and len(args) == 4:
        verify(*(Path(arg) for arg in args))
    elif action == 'require-link-coverage' and len(args) == 1:
        require_link_coverage(Path(args[0]))
    else:
        raise SystemExit('Expected write, verify, or require-link-coverage')
