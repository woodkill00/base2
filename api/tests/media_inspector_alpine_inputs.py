"""Fetch the hash-bound Alpine closure and verify installation without networking."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import urllib.request

ARCHIVE = Path('/locked-apk')
ROOT = Path('/runtime-root')
KEY = 'alpine-devel@lists.alpinelinux.org-6165ee59.rsa.pub'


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


def fetch(lock):
    assert lock['repository'] == 'https://dl-cdn.alpinelinux.org/alpine/v3.24/main/x86_64'
    ARCHIVE.mkdir(exist_ok=True)
    for row, path in entries(lock):
        with urllib.request.urlopen(lock['repository'] + '/' + path.name, timeout=60) as response:
            path.write_bytes(response.read())
        assert digest(path) == row['sha256'], f'Unexpected signed package bytes: {row["name"]}'
    key = Path('/etc/apk/keys') / KEY
    pub = subprocess.check_output(['openssl', 'pkey', '-pubin', '-in', str(key), '-outform', 'DER'])
    assert hashlib.sha256(pub).hexdigest() == lock['repositoryKeySha256']
    ARCHIVE.joinpath('keys').mkdir(exist_ok=True)
    ARCHIVE.joinpath('keys', KEY).write_bytes(key.read_bytes())


def installed(root):
    data = root.joinpath('lib/apk/db/installed').read_text()
    result = {}
    for paragraph in data.strip().split('\n\n'):
        fields = {row[0]: row[2:] for row in paragraph.splitlines() if row[:2] in ('P:', 'V:')}
        assert fields['P'] not in result, 'Duplicate installed identity'
        result[fields['P']] = fields['V']
    return result


def compose(lock):
    records = list(entries(lock))
    assert all(digest(path) == row['sha256'] for row, path in records), 'Offline package digest mismatch'
    ROOT.mkdir(exist_ok=True)
    keys = ROOT.joinpath('etc/apk/keys')
    keys.mkdir(parents=True, exist_ok=True)
    keys.joinpath(KEY).write_bytes(ARCHIVE.joinpath('keys', KEY).read_bytes())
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
        'NAME="Alpine Linux"\nID=alpine\nVERSION_ID=3.24.4\nPRETTY_NAME="Alpine Linux v3.24"\n'
        'HOME_URL="https://alpinelinux.org/"\n')
    ROOT.joinpath('etc/alpine-release').write_text(lock['release'] + '\n')


if __name__ == '__main__':
    operation, argument = sys.argv[1:]
    actions = {'fetch': fetch, 'compose': compose}
    actions[operation](json.loads(Path(argument).read_text()))
