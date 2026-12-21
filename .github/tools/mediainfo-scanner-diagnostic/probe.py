"""Scratch-only diagnostic. Never a release, upload, or CVE gate."""
from datetime import UTC, timedelta
from hashlib import file_digest, sha256
from importlib.util import module_from_spec, spec_from_file_location
import json
import os
from pathlib import Path
import re
import sys

DISTRIBUTION_BINARY = '67d0546a451e46e2c240edc29bf4d36afd591166fad33e8e42c0d3e98b4d8b09'
SMALL = '41a5dfdcd8e16d71c89fc78e03a6c00344018ce980bf62b98e56635db9bc7c21'
LARGE = 'eb4724089f6326f55f5dc6c0a593ac97b50afd5cfede37b76b03a025b6fa5d08'
FIXTURES = ((1793, SMALL), (26214400, LARGE))
DB_NAMES = {'main', 'daily', 'bytecode'}
BAKED = {
    'main': ('main.cvd', '0b2182d229f46981ec8f535382222f7c9dfdd656b250ad47988b910a8d302365'),
    'daily': ('daily.cvd', 'af225cec554b3927266ccf48848ce21e328d6df1681cc4eb27483d264b53798b'),
    'bytecode': ('bytecode.cvd', '6d4aa01f219e988060fc419f495d07f27e0cdf1a2cccc065971da922c76f7ffb'),
}
HEX = re.compile(r'[a-f0-9]{64}')
FILE = re.compile(r'(main|daily|bytecode)\.(cvd|cld)')
HEX_ID = re.compile(r'sha256:[a-f0-9]{64}')
SAFE_RESULT = {'clean', 'allocation_failed', 'executor_unavailable', 'scan_incomplete'}
STARTUP_FAILURES = {
    'transport_identity', 'scanner_binary_identity', 'scanner_resource_identity',
    'scanner_uid_identity', 'definitions_manifest_identity', 'definitions_health_identity',
    'fixture_identity', 'definitions_postcheck',
}


def tokenize_manifest(data):
    if len(data) > 256:
        raise ValueError
    rows = {}
    for line in data.decode('ascii').splitlines():
        digest, file = line.split('  ')
        if FILE.fullmatch(file) is None or HEX.fullmatch(digest) is None or file.split('.')[0] in rows:
            raise ValueError
        rows[file.split('.')[0]] = file, digest
    if set(rows) != DB_NAMES:
        raise ValueError
    return rows


def database_digest(data, root):
    rows = tokenize_manifest(data)
    expected = {name for name, _ in rows.values()}
    for entry in root.iterdir():
        # The approved updater may retain detached signatures and its own
        # bookkeeping; unidentified insertable database files fail closed.
        if entry.is_symlink() or not entry.is_file() or (entry.name not in expected
                and entry.name not in {'freshclam.dat', 'mirrors.dat'}
                and re.fullmatch(r'(main|daily|bytecode)-[0-9]{1,12}\.(cvd|cld)\.sign', entry.name) is None):
            raise ValueError
    for name, digest in rows.values():
        candidate = root / name
        if candidate.is_symlink() or not candidate.is_file():
            raise ValueError
        with candidate.open('rb') as stream:
            if file_digest(stream, 'sha256').hexdigest() != digest:
                raise ValueError
    return sha256(data).hexdigest()


def get_case(seed, size, digest):
    if not isinstance(seed, bytes) or len(seed) != 1793 or sha256(seed).hexdigest() != SMALL:
        raise ValueError
    if (size, digest) not in FIXTURES:
        raise ValueError
    data = seed
    if size > len(seed):
        atom = size - len(seed)
        data = seed + atom.to_bytes(4, 'big') + b'free' + bytes(atom - 8)
    if len(data) != size or sha256(data).hexdigest() != digest:
        raise ValueError
    return data


def result(service, data):
    facts = {'status': 'executor_unavailable', 'nativeExit': None, 'matchingFileHash': False}

    def run(argv, **kwargs):
        outcome = service._fixed_run(argv, **kwargs)
        if type(outcome.returncode) is int and -127 <= outcome.returncode <= 255:
            facts['nativeExit'] = outcome.returncode
        output = (outcome.stdout + outcome.stderr).lower()
        facts['status'] = 'allocation_failed' if (
            b'fmap_new() failed' in output or b"can't allocate memory" in output
            or b'cannot allocate memory' in output
        ) else 'scan_incomplete'
        return outcome

    try:
        if service._scan(data, run=run) == 'clean' and facts['nativeExit'] == 0:
            facts['status'] = 'clean'
            facts['matchingFileHash'] = True  # strict hash equality enforced by held scanner candidate
    except service.MediaInspectorServiceError:
        pass
    assert facts['status'] in SAFE_RESULT
    return facts


def main():
    if len(sys.argv) != 6:
        return 1
    context, image, commit, transport_sha, serial = sys.argv[1:]
    if (context not in ('baked', 'fresh') or HEX_ID.fullmatch(image) is None
            or re.fullmatch(r'[a-f0-9]{40}', commit) is None or HEX.fullmatch(transport_sha) is None
            or not (serial == '-' if context == 'baked' else re.fullmatch(r'[0-9]{1,12}', serial))):
        return 1
    receipt = {'schemaVersion': 1, 'purpose': 'diagnostic_only', 'imageId': image,
               'sourceCommit': commit, 'definitionsContext': context,
               'scannerTransportSha256': transport_sha, 'status': 'identity_unverified', 'fixtures': []}
    stage = 'transport_identity'
    try:
        # Both imports are fixed trusted files, never user-selected input.
        sys.path[:0] = ['/app/vendor', '/app']
        path = Path('/diagnostic-transport.py')
        with path.open('rb') as stream:
            if file_digest(stream, 'sha256').hexdigest() != transport_sha:
                raise ValueError
        spec = spec_from_file_location('_sealed_diagnostic_transport', path)
        service = module_from_spec(spec)
        spec.loader.exec_module(service)
        stage = 'scanner_binary_identity'
        with Path('/usr/bin/clamscan').open('rb') as stream:
            if file_digest(stream, 'sha256').hexdigest() != DISTRIBUTION_BINARY:
                raise ValueError
        stage = 'scanner_resource_identity'
        if (service.SCANNER_ADDRESS_SPACE_BYTES, service.MAX_RUNNER_OUTPUT) != (1073741824, 15728640):
            raise ValueError
        stage = 'scanner_uid_identity'
        identity = service._fixed_run(
            ['/usr/bin/python', '-I', '-B', '-c',
             'import os; print(os.getuid(), os.geteuid(), os.getgid(), os.getegid(), os.getgroups())'],
            timeout=5, maximum_output=256,
        )
        if (identity.returncode != 0
                or identity.stdout not in (b'65534 65534 65534 65534 []\n',
                                            b'65534 65534 65534 65534 [65534]\n')):
            raise ValueError
        receipt['scannerUid'] = 65534
        receipt['scannerGid'] = 65534
        stage = 'definitions_manifest_identity'
        expected = sys.stdin.buffer.read(257)
        if context == 'baked' and tokenize_manifest(expected) != BAKED:
            raise ValueError
        receipt['definitionsManifestSha256'] = database_digest(expected, Path('/var/lib/clamav'))
        stage = 'definitions_health_identity'
        if context == 'baked':
            # Only the diagnostic freshness reference is historical. Signatures
            # and scanner time/resource controls are unchanged.
            version = service._fixed_run(['/usr/bin/clamscan', '--database=/var/lib/clamav', '--version'],
                                         timeout=5, maximum_output=4096, scanner_memory=True)
            text = version.stdout.decode('ascii').strip()
            row = service.CLAM_VERSION.fullmatch(text)
            if version.returncode or row is None:
                raise ValueError
            when = service.parsedate_to_datetime(row[3])
            if when.tzinfo is None:
                # Match the scanner's existing UTC interpretation for ctime output.
                when = when.replace(tzinfo=UTC)
            def clock():
                return when + timedelta(hours=1)
            health = lambda: service._scanner_health(run=service._fixed_run, now=clock)
        else:
            health = lambda: service._scanner_health(run=service._fixed_run)
        defined = health()
        observed_serial = defined['definitionsVersion']
        if (defined['version'] != '1.5.5' or not isinstance(observed_serial, str)
                or re.fullmatch(r'[0-9]{1,12}', observed_serial) is None
                or (context == 'fresh' and observed_serial != serial)):
            raise ValueError
        receipt['definitionsVersion'] = observed_serial
        stage = 'fixture_identity'
        with Path('/diagnostic-fixture.mp4').open('rb') as f:
            seed = f.read(1794)
        for size, digest in FIXTURES:
            outcome = result(service, get_case(seed, size, digest))
            receipt['fixtures'].append(dict(byteSize=size, sourceSha256=digest, **outcome))
        stage = 'definitions_postcheck'
        if health() != defined:
            receipt['status'] = 'definitions_changed'
        elif all(row['status'] == 'clean' for row in receipt['fixtures']):
            receipt['status'] = 'passed_diagnostic_only'
        else:
            receipt['status'] = 'not_completed'
    except (ValueError, OSError, AttributeError, ImportError, AssertionError, KeyError):
        # Do not keep partial fixture rows or expose exception messages here.
        receipt['fixtures'] = []
        receipt['startupFailure'] = stage
    print(json.dumps(receipt, sort_keys=True), flush=True)
    return 0 if receipt['status'] == 'passed_diagnostic_only' else 1


if __name__ == '__main__':
    raise SystemExit(main())
