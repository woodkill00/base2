"""Scratch-only diagnostic. Never a release, upload, or CVE gate."""
from datetime import UTC, datetime, timedelta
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
    'fixture_identity', 'definitions_postcheck', 'definitions_detached_unproven',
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


DEFINITION_ERRORS = {
    'definitions_manifest_format', 'definitions_directory_unreadable',
    'definitions_unexpected_entry', 'definitions_entry_not_regular',
    'definitions_file_unreadable', 'definitions_digest_mismatch',
}
STARTUP_FAILURES.update(DEFINITION_ERRORS)


class DefinitionError(ValueError):
    pass


def manifest_rows(data):
    try:
        return tokenize_manifest(data)
    except ValueError as exc:
        raise DefinitionError('definitions_manifest_format') from exc


def check_inventory(rows, entries):
    expected = {name for name, _ in rows.values()}
    seen = set()
    for name, regular in entries:
        if not regular:
            raise DefinitionError('definitions_entry_not_regular')
        if name in seen or (name not in expected and name not in {'freshclam.dat', 'mirrors.dat'}
                and re.fullmatch(r'(main|daily|bytecode)-[0-9]{1,12}\.(cvd|cld)\.sign', name) is None):
            raise DefinitionError('definitions_unexpected_entry')
        seen.add(name)
    if not expected <= seen:
        raise DefinitionError('definitions_file_unreadable')


def database_digest(data, root):
    rows = manifest_rows(data)
    try:
        entries = [(entry.name, not entry.is_symlink() and entry.is_file()) for entry in root.iterdir()]
    except OSError as exc:
        raise DefinitionError('definitions_directory_unreadable') from exc
    check_inventory(rows, entries)
    for name, digest in rows.values():
        try:
            with (root / name).open('rb') as stream:
                actual = file_digest(stream, 'sha256').hexdigest()
        except OSError as exc:
            raise DefinitionError('definitions_file_unreadable') from exc
        if actual != digest:
            raise DefinitionError('definitions_digest_mismatch')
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


CGROUP = Path('/sys/fs/cgroup')
EVENT_KEYS = ('max', 'oom', 'oom_kill')


def cgroup_events():
    def read(name):
        with (CGROUP / name).open('rb') as stream:
            return stream.read(1025)
    with Path('/proc/self/cgroup').open('rb') as stream:
        if stream.read(64) != b'0::/\n':
            raise ValueError
    if read('memory.max').strip() != b'1610612736' or read('memory.swap.max').strip() != b'0':
        raise ValueError
    data = read('memory.events.local')
    if len(data) > 1024:
        raise ValueError
    rows = {}
    for line in data.splitlines():
        k, v = line.decode('ascii').split()
        if k in rows or not re.fullmatch(r'[0-9]{1,20}', v):
            raise ValueError
        rows[k] = int(v)
    try:
        current = read('memory.current').strip()
        rss = int(current) if re.fullmatch(rb'[0-9]{1,16}', current) else None
        if rss is not None and not 0 <= rss <= 1610612736:
            rss = None
    except OSError:
        rss = None
    return tuple(rows[k] for k in EVENT_KEYS), rss


def compare(service, seed, health, defined):
    data = get_case(seed, *FIXTURES[-1])
    def run(arm, sample):
        native = service._fixed_run
        direct = lambda *a, **kw: native(*a, **kw, compare_as=(arm == 1280))
        wrapped = type('Arm', (), {})()
        wrapped._fixed_run = direct
        wrapped._scan = service._scan
        wrapped.MediaInspectorServiceError = service.MediaInspectorServiceError
        return dict(asMiB=arm, cgroupMemoryCurrentBytes=sample[1], **result(wrapped, data))
    try:
        before = cgroup_events()
    except (ValueError, OSError, KeyError):
        return dict(status='comparison_environment_unverified', arms=[])
    control = run(1024, before)
    arms = [control]
    try:
        after = cgroup_events()
        if after[0] != before[0]:
            return dict(status='comparison_memory_event', arms=arms)
        if health() != defined:
            return dict(status='comparison_definitions_changed', arms=arms)
        if control['status'] != 'allocation_failed':
            return dict(status='comparison_control_only', arms=arms)
        if control['nativeExit'] != 2:
            return dict(status='comparison_control_only', arms=arms)
        ready = cgroup_events()
        if ready[0] != after[0]:
            return dict(status="comparison_memory_event", arms=arms)
        arms.append(run(1280, ready))
        if cgroup_events()[0] != after[0]:
            return dict(status='comparison_memory_event', arms=arms)
        if health() != defined:
            return dict(status='comparison_definitions_changed', arms=arms)
        return dict(status='comparison_completed_diagnostic_only', arms=arms)
    except (ValueError, OSError, KeyError):
        return dict(status='comparison_environment_unverified', arms=arms)



def parse_detached_payload(payload):
    expected, sep, proof = payload.partition(b'---detached---\n')
    if (not sep or len(payload) > 1024 or not 0 < len(expected) <= 256
            or not expected.endswith(b'\n') or not 0 < len(proof) <= 512):
        raise ValueError
    return expected, proof


def main():
    if len(sys.argv) not in (6, 7):
        return 1
    context, image, commit, transport_sha, serial = sys.argv[1:6]
    comparison = sys.argv[6:] == ['compare-fresh']
    if len(sys.argv) == 7 and (not comparison or context != 'fresh'):
        return 1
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
        proof = b''
        if comparison:
            stage = 'definitions_detached_unproven'
            expected, proof = parse_detached_payload(sys.stdin.buffer.read(1025))
        else:
            expected = sys.stdin.buffer.read(257)
        if context == 'baked' and manifest_rows(expected) != BAKED:
            raise DefinitionError('definitions_digest_mismatch')
        if comparison:
            receipt['definitionsManifestSha256'] = sha256(expected).hexdigest()
        else:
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
        if comparison:
            stage='definitions_detached_unproven'
            module_spec=spec_from_file_location('_private_frozen_bundle', Path('/diagnostic-frozen-bundle.py'))
            bundle=module_from_spec(module_spec)
            module_spec.loader.exec_module(bundle)
            root=Path('/var/lib/clamav')
            if not os.statvfs(root).f_flag & os.ST_RDONLY:
                raise ValueError
            before=bundle.snapshot(root, expected, proof, observed_serial, int(datetime.now(UTC).timestamp()))
            receipt.update(compare(service, seed, health, defined))
            try:
                unchanged=before==bundle.snapshot(root, expected, proof, observed_serial,
                                                  int(datetime.now(UTC).timestamp()))
            except (ValueError, OSError):
                unchanged=False
            if not unchanged:
                receipt['status']='comparison_definitions_changed'
                receipt['arms']=[]
            receipt['bundleUnchanged']=unchanged
            receipt['comparisonInput'] = {'byteSize': FIXTURES[-1][0], 'sourceSha256': FIXTURES[-1][1]}
            print(json.dumps(receipt, sort_keys=True), flush=True)
            return 1  # comparison is evidence only; never report a passing scanner lane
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
    except DefinitionError as exc:
        receipt['fixtures'] = []
        receipt['startupFailure'] = str(exc)
    except (ValueError, OSError, AttributeError, ImportError, AssertionError, KeyError):
        # Do not keep partial fixture rows or expose exception messages here.
        receipt['fixtures'] = []
        receipt['startupFailure'] = stage
    print(json.dumps(receipt, sort_keys=True), flush=True)
    return 0 if receipt['status'] == 'passed_diagnostic_only' else 1


if __name__ == '__main__':
    raise SystemExit(main())
