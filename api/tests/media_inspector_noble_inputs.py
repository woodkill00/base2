"""Build-time authentication and least-functionality assembly for Noble amd64."""
from __future__ import annotations

import argparse
import hashlib
import json
import lzma
from pathlib import Path
import re
import shutil
import subprocess
import sys

HOSTS = {'noble': 'archive.ubuntu.com', 'noble-updates': 'archive.ubuntu.com',
         'noble-security': 'security.ubuntu.com'}
INDEX = 'main/binary-amd64/Packages.xz'
ARCHIVE_KEY = 'F6ECB3762474EDA9D21B7022871920D1991BC93C'
KEYRING = '/usr/share/keyrings/ubuntu-archive-keyring.gpg'
SET_PRIV_SLICE = ['usr/bin/setpriv', 'usr/share/doc/util-linux/copyright']


def sha(path: Path) -> str:
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def get(url: str, path: Path) -> None:
    try:
        subprocess.run(['curl', '--fail', '--silent', '--show-error', '--location',
                        '--proto', '=https', '--proto-redir', '=https', '--max-time', '120',
                        '--retry', '2', '--output', str(path), url], check=True)
    except subprocess.CalledProcessError as error:
        path.unlink(missing_ok=True)
        raise OSError(f'Ubuntu archive transfer failed: {url}') from error


def get_package(suite: str, archive_path: str, destination: Path) -> None:
    preferred = HOSTS[suite]
    mirrors = [preferred, *sorted(set(HOSTS.values()) - {preferred})]
    failures = []
    for host in mirrors:
        try:
            get(f'https://{host}/ubuntu/{archive_path}', destination)
            return
        except OSError as error:
            failures.append(str(error))
    raise OSError('; '.join(failures))


def stanzas(content: str) -> list[dict[str, str]]:
    return [dict(line.split(': ', 1) for line in block.splitlines()
                 if ': ' in line and not line[:1].isspace())
            for block in content.strip().split('\n\n')]


def signed_records(suite: str, root: Path) -> tuple[dict, dict]:
    web = f'https://{HOSTS[suite]}/ubuntu/dists/{suite}'
    release = root / f'{suite}.InRelease'
    get(f'{web}/InRelease', release)
    status = subprocess.check_output(
        ['gpgv', '--status-fd', '1', '--keyring', KEYRING, str(release)], text=True)
    accepted = {line.split()[2] for line in status.splitlines()
                if line.startswith('[GNUPG:] VALIDSIG ')}
    if ARCHIVE_KEY not in accepted:
        raise ValueError(f'Unexpected archive signing key: {suite}')
    verified = release.read_text().split('\n\n', 1)[1].split('-----BEGIN PGP SIGNATURE-----')[0]
    if f'\nSuite: {suite}\n' not in ('\n' + verified):
        raise ValueError(f'Wrong Ubuntu suite for {suite}')
    sha_section = verified.split('\nSHA256:\n', 1)[1]
    entries = [line.split() for line in sha_section.splitlines() if line.startswith(' ')]
    match = [fields for fields in entries if len(fields) == 3 and fields[2] == INDEX]
    if len(match) != 1:
        raise ValueError(f'Missing signed archive index: {suite}')
    expected, length, _ = match[0]
    packages = root / f'{suite}.Packages.xz'
    if '\nAcquire-By-Hash: yes\n' not in verified:
        raise ValueError(f'Archive has no immutable index path: {suite}')
    get(f'{web}/{INDEX.rsplit("/", 1)[0]}/by-hash/SHA256/{expected}', packages)
    if sha(packages) != expected or packages.stat().st_size != int(length):
        raise ValueError(f'Archive index content failed signature binding: {suite}')
    records = {(record['Package'], record['Version'], record['Architecture']): record
               for record in stanzas(lzma.decompress(packages.read_bytes()).decode())
               if 'Package' in record}
    return records, {'inReleaseSha256': sha(release), 'packageIndexSha256': expected}


def check(lock: dict) -> list[dict]:
    if (lock['repository']['signer'] != ARCHIVE_KEY
            or lock['repository']['suite'] != 'noble' or lock['platform'] != 'linux/amd64'):
        raise ValueError('Unexpected native package trust root')
    packages = lock['debs']
    names = set()
    for item in packages:
        name = item['name']
        version = item.get('version')
        if (not isinstance(name, str) or not re.fullmatch(r'[a-z0-9][a-z0-9+.-]{1,127}', name)
                or not isinstance(version, str) or len(version) > 256
                or not re.fullmatch(r'(?:[0-9]+:)?[0-9][a-zA-Z0-9.+~-]*', version)):
            raise ValueError('Invalid locked package name or version')
        if (name in names
                or item['architecture'] not in {'amd64', 'all'} or item['suite'] not in HOSTS
                or not re.fullmatch(r'pool/main/[a-z0-9]{1,5}/[a-z0-9+.-]+/[a-zA-Z0-9+.:_~%-]+\.deb', item['archivePath'])
                or not re.fullmatch(r'[a-f0-9]{64}', item['sha256'])
                or not item['roles'] or set(item['roles']) - {'build', 'runtime'}):
            raise ValueError(f'Invalid or duplicate locked package: {name}')
        if item.get('files') != (SET_PRIV_SLICE if name == 'util-linux' else None):
            raise ValueError(f'Unrecognized package slice: {name}')
        names.add(name)
    return packages


def prepare(lock: dict, output: Path) -> None:
    output.mkdir(parents=True, exist_ok=True)
    packages = check(lock)
    metadata = {suite: signed_records(suite, output) for suite in HOSTS}
    for item in packages:
        records, _ = metadata[item['suite']]
        record = records.get((item['name'], item['version'], item['architecture']), {})
        if record.get('Filename') != item['archivePath'] or record.get('SHA256') != item['sha256']:
            print(f'base2-package-mismatch:{item["name"]} version={item["version"]}', file=sys.stderr)
            raise ValueError(f'Exact package missing from signed Ubuntu index: {item["name"]}')
        get_package(item['suite'], item['archivePath'], output / (item['name'] + '.deb'))
        if sha(output / (item['name'] + '.deb')) != item['sha256']:
            raise ValueError(f'Invalid .deb content: {item["name"]}')
    (output / 'repository-evidence.json').write_text(json.dumps({
        'distribution': 'ubuntu', 'release': '24.04', 'archiveSigner': ARCHIVE_KEY,
        'metadata': {suite: evidence for suite, (_, evidence) in metadata.items()},
        'packageCount': len(packages),
    }, sort_keys=True) + '\n')


def verify_builder(lock: dict) -> None:
    apis = {'libc6', 'libgcc-s1', 'gcc-14-base', 'libssl3t64',
            'libffi8', 'libstdc++6', 'libjpeg-turbo8', 'zlib1g', 'libbz2-1.0', 'liblzma5', 'libzstd1', 'libcap-ng0'}
    for item in check(lock):
        if 'build' not in item['roles'] and item['name'] not in apis:
            continue
        value = subprocess.check_output(
            ['dpkg-query', '-W', '-f=${Version}\t${Status}', item['name']], text=True)
        if value != item['version'] + '\tinstall ok installed':
            raise ValueError(f'Builder native version mismatch: {item["name"]}')


def compose(lock: dict, inputs: Path, root: Path) -> None:
    records = []
    all_files = {}
    root.mkdir(parents=True, exist_ok=True)
    for item in check(lock):
        if 'runtime' not in item['roles']:
            continue
        name = item['name']
        deb = inputs / (name + '.deb')
        if sha(deb) != item['sha256']:
            raise ValueError(f'Offline .deb hash mismatch: {name}')
        control = subprocess.check_output(['dpkg-deb', '-f', str(deb)], text=True)
        fields = stanzas(control)[0]
        if (fields.get('Package'), fields.get('Version'), fields.get('Architecture')) != (
                name, item['version'], item['architecture']):
            raise ValueError(f'Native package control mismatch: {name}')
        rows = control.strip().splitlines()
        if any(line.startswith('Status:') for line in rows):
            raise ValueError(f'Archive unexpectedly contains install status: {name}')
        # A full Ubuntu package is the vulnerability identity even when only an
        # explicitly scoped subset of it is present. Keep its original control.
        if item.get('files'):
            extracted = inputs / ('payload-' + name)
            extracted.mkdir(exist_ok=True)
            subprocess.run(['dpkg-deb', '-x', str(deb), str(extracted)], check=True)
            for path in item['files']:
                origin = extracted / path
                target = root / path
                if not origin.is_file() or origin.is_symlink():
                    raise ValueError(f'Package slice missing ordinary file: {path}')
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(origin, target)
                all_files[path] = {'package': name, 'sha256': sha(target)}
            rows.append('X-Base2-Slice: setpriv and copyright only')
        else:
            subprocess.run(['dpkg-deb', '-x', str(deb), str(root)], check=True)
        records.append('\n'.join([rows[0], 'Status: install ok installed', *rows[1:]]))
    status = root / 'var/lib/dpkg/status'
    status.parent.mkdir(parents=True, exist_ok=True)
    status.write_text('\n\n'.join(records) + '\n\n')
    evidence = root / 'usr/local/share/base2/native-slices.json'
    evidence.parent.mkdir(parents=True, exist_ok=True)
    evidence.write_text(json.dumps(all_files, sort_keys=True) + '\n')


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument('mode', choices=['prepare', 'compose', 'verify-builder'])
    parser.add_argument('lock', type=Path)
    parser.add_argument('inputs', nargs='?', type=Path)
    parser.add_argument('root', nargs='?', type=Path)
    args = parser.parse_args()
    lock = json.loads(args.lock.read_text())
    if args.mode == 'prepare':
        prepare(lock, args.inputs)
    elif args.mode == 'compose':
        compose(lock, args.inputs, args.root)
    else:
        verify_builder(lock)


if __name__ == '__main__':
    main()
