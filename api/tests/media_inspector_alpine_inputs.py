"""Fetch the hash-bound Alpine closure and verify installation without networking."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import urllib.request

MEDIAINFO_REPOSITORIES = {
    name: f'https://dl-cdn.alpinelinux.org/alpine/v3.25/{name}/x86_64'
    for name in ('main', 'community')
}
MEDIAINFO_KEY_SHA256 = '207e4696d3c05f7cb05966aee557307151f1f00217af4143c1bcaf33b8df733f'

ARCHIVE = Path('/locked-apk')
ROOT = Path('/runtime-root')
KEY = 'alpine-devel@lists.alpinelinux.org-6165ee59.rsa.pub'


MEDIAINFO_AUDIO_RUNTIME = {
    'libflac': ('1.5.0-r0', 215500, '380bce29ccdac10e4707bc8dd11ad53877dd06551b97801de134023284c1c210'),
    'libogg': ('1.3.6-r0', 20891, '0df8d9855c8da0fd5180d5fdcd26afad8e5263ce30875e1872ca7d15488c0dd8'),
    'libvorbis': ('1.3.7-r2', 183890, '07ae63a2f5794f3a147d12e8779ffc57c95d0224cb518267f83b4aa99b0015c0'),
    'opus': ('1.6.1-r0', 270024, 'b6f3280b3fa256c710d1ec0e96b3a6c9c999f1c72a050494efbb49098ea4e778'),
    'opusfile': ('0.12-r6', 37284, 'fac23370bb9f0d5d19b40453302afae70f9698255784adcbe71b2d95a9f8a89f'),
}
MEDIAINFO_WEBM_RUNTIME = {'libebml': ('1.4.7-r0', 43564, '8b5940d37daa861189c675554bc6b831e98e96209f49e93bd39e4c81756ae726'), 'libmatroska': ('1.7.2-r0', 119790, 'a6da7475115ed09986c261f5c8dee7ee5b9711ff41c7d47073519d20dba13d63')}
MEDIAINFO_WEBM_HEADERS = {'libebml-dev': ('1.4.7-r0', '607dc5d32e4bca7d15d81fe42ce6323d4aa7f782df01123e0842e377c71f2adc'), 'libmatroska-dev': ('1.7.2-r0', '84436dccc55a36ee33b360fe97a5755dd928f66c4a673a0e6eeba540615edb83')}
MEDIAINFO_AUDIO_HEADERS = {
    'libogg-dev': ('1.3.6-r0', 'a213c4f41a598675587dc6ddceda06a3a4ca91bec4109c26e451111fd1f35cab'),
    'libvorbis-dev': ('1.3.7-r2', '3fa32303893df3bde3deb53d55888e56dc6f5afd3334c5015a20d173d92d2316'),
}
MEDIAINFO_AUDIO_HEADER_BYTES = 70_249


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def entries(lock):
    records = lock['apks']
    assert len({row['name'] for row in records}) == len(records)
    for row in records:
        assert re.fullmatch(r'[a-z0-9+.-]+', row['name'])
        assert re.fullmatch(r'[0-9][A-Za-z0-9_.+-]*-r[0-9]+', row['version'])
        assert re.fullmatch(r'[0-9a-f]{64}', row['sha256'])
        yield row, ARCHIVE / f"{row['name']}-{row['version']}.apk"



def is_mediainfo(lock):
    if lock['release'] == '3.25.1':
        assert lock['schemaVersion'] == 4
        assert lock['baseImage'] == 'alpine@sha256:4982316723c1242097cdb63f1362899011d8f95168da8a619a774453b7d9e1c1'
        assert lock['platform'] == 'linux/amd64'
        assert lock['repositories'] == MEDIAINFO_REPOSITORIES
        assert lock['repositoryKey'] == {'name': KEY, 'bytes': 800, 'sha256': MEDIAINFO_KEY_SHA256}
        assert lock['mediaInfo'] == {
            'name': 'libmediainfo', 'version': '26.10-r1', 'libraryPath': '/usr/lib/libmediainfo.so.0',
            'librarySha256': '51790f10e1d42ee58e291b6ad45469635bac5b4d9f3ca669c9e9b2c1edd4b159',
        }
        assert len(lock['apks']) == 34
        assert sum(row['archiveBytes'] for row in lock['apks']) == 11_193_062
        assert {row['name']: (row['version'], row['archiveBytes'], row['sha256'])
                for row in lock['apks'] if row['name'] in MEDIAINFO_AUDIO_RUNTIME} == MEDIAINFO_AUDIO_RUNTIME
        assert {row['name']: (row['version'], row['archiveBytes'], row['sha256'])
                for row in lock['apks'] if row['name'] in MEDIAINFO_WEBM_RUNTIME} == MEDIAINFO_WEBM_RUNTIME
        headers = MEDIAINFO_AUDIO_HEADERS | MEDIAINFO_WEBM_HEADERS
        assert len(lock['audioBuildApks']) == len(headers)
        assert {row['name']: (row['version'], row['sha256'])
                for row in lock['audioBuildApks']} == headers
        assert all(row['repository'] == ('community' if row['name'] in MEDIAINFO_WEBM_HEADERS else 'main')
                   for row in lock['audioBuildApks'])
        assert lock['audioBuildArchiveBytes'] == MEDIAINFO_AUDIO_HEADER_BYTES
        assert not {row['name'] for row in lock['apks']} & headers.keys()
        assert any(row['name'] == 'libmediainfo' and row['version'] == '26.10-r1'
                   and row['sha256'] == '20072729ddf0cb59c603c90db76ccc6ba8bbc9b9449e10322b08c5b5d7c54750'
                   for row in lock['apks'])
        return True
    assert lock['release'] == '3.24.4'
    assert lock['repository'] == 'https://dl-cdn.alpinelinux.org/alpine/v3.24/main/x86_64'
    return False


def validate_mediainfo_apk(row):
    assert row['repository'] == ('community' if row['name'] in {'libmediainfo', 'libzen', *MEDIAINFO_WEBM_RUNTIME} else 'main')
    assert type(row['archiveBytes']) is int and 0 < row['archiveBytes'] <= 3_188_441


def validate_mediainfo_key(key):
    assert key.is_file() and not key.is_symlink()
    assert key.stat().st_size == 800 and digest(key) == MEDIAINFO_KEY_SHA256


def fetch(lock):
    mediainfo = is_mediainfo(lock)
    ARCHIVE.mkdir(exist_ok=True)
    for row, path in entries(lock):
        if mediainfo:
            validate_mediainfo_apk(row)
            repository = lock['repositories'][row['repository']]
        else:
            repository = lock['repository']
        url = repository + '/' + path.name
        with urllib.request.urlopen(url, timeout=60) as response:
            if mediainfo:
                assert response.geturl() == url
                data = response.read(row['archiveBytes'] + 1)
                assert len(data) == row['archiveBytes'], f'Unexpected signed package size: {row["name"]}'
            else:
                data = response.read()
        path.write_bytes(data)
        assert digest(path) == row['sha256'], f'Unexpected signed package bytes: {row["name"]}'
    key = Path('/etc/apk/keys') / KEY
    if mediainfo:
        validate_mediainfo_key(key)
    else:
        pub = subprocess.check_output(['openssl', 'pkey', '-pubin', '-in', str(key), '-outform', 'DER'])
        assert hashlib.sha256(pub).hexdigest() == lock['repositoryKeySha256']
    ARCHIVE.joinpath('keys').mkdir(exist_ok=True)
    ARCHIVE.joinpath('keys', KEY).write_bytes(key.read_bytes())
    if mediainfo:
        fetch_audio_build(lock)



def audio_build_entries(lock):
    for row in lock['audioBuildApks']:
        yield row, ARCHIVE / 'audio-build' / f"{row['name']}-{row['version']}.apk"


def checked_audio_build_archives(lock):
    records = list(audio_build_entries(lock))
    assert all(path.is_file() and not path.is_symlink() for _, path in records)
    assert sum(path.stat().st_size for _, path in records) == MEDIAINFO_AUDIO_HEADER_BYTES
    assert all(digest(path) == row['sha256'] for row, path in records)
    return records


def fetch_audio_build(lock):
    (ARCHIVE / 'audio-build').mkdir(exist_ok=True)
    available = MEDIAINFO_AUDIO_HEADER_BYTES
    for row, path in audio_build_entries(lock):
        url = lock['repositories'][row['repository']] + '/' + path.name
        with urllib.request.urlopen(url, timeout=60) as response:
            assert response.geturl() == url
            data = response.read(available + 1)
        assert 0 < len(data) <= available, f'Unexpected audio header package size: {row["name"]}'
        path.write_bytes(data)
        available -= len(data)
        assert digest(path) == row['sha256'], f'Unexpected signed audio header bytes: {row["name"]}'
    assert available == 0
    checked_audio_build_archives(lock)


def add_audio_build(lock):
    assert is_mediainfo(lock)
    records = checked_audio_build_archives(lock)
    # Link against the two runtime archives, not a second library profile.
    for row, path in entries(lock):
        if row['name'] not in {'libogg', 'libvorbis', *MEDIAINFO_WEBM_RUNTIME}:
            continue
        validate_mediainfo_apk(row)
        assert path.is_file() and not path.is_symlink()
        assert path.stat().st_size == row['archiveBytes'] and digest(path) == row['sha256']
        records.append((row, path))
    assert len(records) == 8
    key = ARCHIVE / 'keys' / KEY
    assert {p.name for p in key.parent.iterdir()} == {KEY}
    validate_mediainfo_key(key)
    before = installed(Path('/'))
    assert all(before.get(row['name'], row['version']) == row['version'] for row, _ in records), (
        'Audio header install must not upgrade an existing native builder package')
    expected = before | {row['name']: row['version'] for row, _ in records}
    subprocess.run(['/sbin/apk', '--no-network', '--no-scripts', '--no-cache', '--no-logfile',
                    '--keys-dir', str(key.parent), '--repositories-file', '/dev/null',
                    '--force-non-repository', 'add', *(str(path) for _, path in records)],
                   check=True, env={'PATH': '/sbin:/usr/sbin:/bin:/usr/bin', 'LC_ALL': 'C'})
    assert installed(Path('/')) == expected, 'Audio header install changed the other builder packages'


def installed(root):
    data = root.joinpath('lib/apk/db/installed').read_text()
    result = {}
    for paragraph in data.strip().split('\n\n'):
        fields = {row[0]: row[2:] for row in paragraph.splitlines() if row[:2] in ('P:', 'V:')}
        assert fields['P'] not in result, 'Duplicate installed identity'
        result[fields['P']] = fields['V']
    return result


def compose(lock):
    mediainfo = is_mediainfo(lock)
    records = list(entries(lock))
    if mediainfo:
        validate_mediainfo_key(ARCHIVE.joinpath('keys', KEY))
        for row, path in records:
            validate_mediainfo_apk(row)
            assert path.is_file() and not path.is_symlink() and path.stat().st_size == row['archiveBytes']
    assert all(digest(path) == row['sha256'] for row, path in records), 'Offline package digest mismatch'
    ROOT.mkdir(exist_ok=True)
    keys = ROOT.joinpath('etc/apk/keys')
    keys.mkdir(parents=True, exist_ok=True)
    keys.joinpath(KEY).write_bytes(ARCHIVE.joinpath('keys', KEY).read_bytes())
    if mediainfo:
        assert not (ROOT / 'lib/apk/db/installed').exists(), 'MediaInfo staging root is not empty'
        assert {key.name for key in keys.iterdir()} == {KEY}, 'Unexpected MediaInfo trust key'
        validate_mediainfo_key(keys / KEY)
        # apk 3 treats local files as non-repository packages. This flag admits
        # them to this disposable image root; it does not permit unsigned APKs.
        subprocess.run(['/sbin/apk', '--root', str(ROOT), '--no-network', '--no-scripts',
                        '--no-cache', '--no-logfile', '--repositories-file', '/dev/null',
                        '--force-non-repository', 'add', '--initdb',
                        *(str(path) for _, path in records)], check=True,
                       env={'PATH': '/sbin:/usr/sbin:/bin:/usr/bin', 'LC_ALL': 'C'})
    else:
        subprocess.run(['apk', '--root', str(ROOT),
                        '--no-network', '--no-scripts', 'add', '--initdb',
                        *(str(path) for _, path in records)], check=True)
    keys.joinpath(KEY).unlink()
    assert installed(ROOT) == {row['name']: row['version'] for row, _ in records}
    launcher = ROOT.joinpath('bin/setpriv')
    assert launcher.is_file() and not launcher.is_symlink(), 'Signed setpriv payload missing'
    compat = ROOT.joinpath('usr/bin/setpriv')
    compat.parent.mkdir(parents=True, exist_ok=True)
    compat.symlink_to('/bin/setpriv')
    ROOT.joinpath('etc/os-release').write_text(
        f'NAME="Alpine Linux"\nID=alpine\nVERSION_ID={lock["release"]}\n'
        f'PRETTY_NAME="Alpine Linux v{"3.25" if mediainfo else "3.24"}"\n'
        'HOME_URL="https://alpinelinux.org/"\n')
    ROOT.joinpath('etc/alpine-release').write_text(lock['release'] + '\n')


if __name__ == '__main__':
    operation, argument = sys.argv[1:]
    actions = {'fetch': fetch, 'compose': compose, 'add-audio-build': add_audio_build}
    actions[operation](json.loads(Path(argument).read_text()))
