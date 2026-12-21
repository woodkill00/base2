"""Strict host validation. Never return arbitrary child strings, even on failure."""
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
from probe import FIXTURES, SAFE_RESULT, STARTUP_FAILURES


def project(raw, rc, context, image, commit, transport, manifest, serial):
    base = dict(schemaVersion=1, purpose='diagnostic_only', imageId=image, sourceCommit=commit,
                definitionsContext=context, scannerTransportSha256=transport)
    failure = dict(base, status='diagnostic_missing_or_invalid', nativeContainerExit=rc, fixtures=[])
    if rc in (124, 137):
        return failure | {'status': 'deadline_or_container_terminated'}
    if rc not in (0, 1) or not 0 < len(raw) <= 2048:
        return failure
    try:
        child = json.loads(raw)
        status, fixtures = child['status'], child['fixtures']
        if any(child.get(k) != v for k, v in base.items()):
            return failure
        if rc == 1 and status == 'identity_unverified' and fixtures == []:
            reason = child.get('startupFailure')
            startup_fields = set(base) | {'status', 'fixtures', 'startupFailure', 'scannerUid', 'scannerGid',
                                          'definitionsVersion', 'definitionsManifestSha256'}
            if isinstance(reason, str) and reason in STARTUP_FAILURES and set(child) <= startup_fields:
                return failure | {'status': 'diagnostic_startup_failed', 'startupFailure': reason}
            return failure

        if status.startswith('comparison_'):
            allowed = {'comparison_input_unverified', 'comparison_environment_unverified',
                       'comparison_memory_event', 'comparison_definitions_changed',
                       'comparison_control_only', 'comparison_completed_diagnostic_only'}
            extra = dict(scannerUid=65534, scannerGid=65534, definitionsVersion=serial,
                         definitionsManifestSha256=sha256(manifest).hexdigest())
            if (rc != 1 or context != 'fresh' or status not in allowed or fixtures != []
                    or set(child) != set(base) | set(extra) | {'status','fixtures','comparisonInput','arms','bundleUnchanged'}
                    or any(child.get(k) != v for k,v in extra.items())):
                return failure
            unchanged=child['bundleUnchanged']
            if type(unchanged) is not bool or not unchanged and (status!='comparison_definitions_changed' or child['arms']!=[]):
                return failure
            size, digest = FIXTURES[-1]
            arms = child['arms']
            if (child['comparisonInput'] != {'byteSize':size, 'sourceSha256':digest}
                    or not isinstance(arms,list) or len(arms) > 2):
                return failure
            for expected, arm in zip((1024,1280), arms):
                if (set(arm) != {'asMiB','status','nativeExit','matchingFileHash','cgroupMemoryCurrentBytes'}
                        or arm['asMiB'] != expected or arm['status'] not in SAFE_RESULT
                        or type(arm['matchingFileHash']) is not bool
                        or (arm['status']=='clean') != arm['matchingFileHash']
                        or (arm['status']=='clean' and arm['nativeExit']!=0)
                        or (arm['nativeExit'] is not None and (type(arm['nativeExit']) is not int
                            or not -127 <= arm['nativeExit'] <= 255))
                        or (arm['cgroupMemoryCurrentBytes'] is not None and
                            (type(arm['cgroupMemoryCurrentBytes']) is not int
                             or not 0 <= arm['cgroupMemoryCurrentBytes'] <= 1610612736))):
                    return failure
            if (len(arms)==2 and (arms[0]['status']!='allocation_failed' or arms[0]['nativeExit']!=2)
                    or status=='comparison_completed_diagnostic_only' and len(arms)!=2
                    or status=='comparison_control_only' and len(arms)!=1):
                return failure
            return dict(base | extra, status=status, nativeContainerExit=rc, fixtures=[],
                        comparisonInput=child['comparisonInput'], bundleUnchanged=unchanged, arms=arms)

        effective = child.get('definitionsVersion') if context == 'baked' else serial
        if not isinstance(effective, str) or re.fullmatch(r'[0-9]{1,12}', effective) is None:
            return failure
        extra = dict(scannerUid=65534, scannerGid=65534, definitionsVersion=effective,
                     definitionsManifestSha256=sha256(manifest).hexdigest())
        if set(child) != set(base) | set(extra) | {'status', 'fixtures'} or any(
            child.get(k) != v for k, v in extra.items()
        ):
            return failure
        if not isinstance(fixtures, list) or len(fixtures) != len(FIXTURES):
            return failure
        for row, (size, digest) in zip(fixtures, FIXTURES):
            if (set(row) != {'byteSize', 'sourceSha256', 'status', 'nativeExit', 'matchingFileHash'}
                or row['byteSize'] != size or row['sourceSha256'] != digest
                or row['status'] not in SAFE_RESULT or type(row['matchingFileHash']) is not bool
                or (row['nativeExit'] is not None and
                    (type(row['nativeExit']) is not int or not -127 <= row['nativeExit'] <= 255))
                or (row['status'] == 'clean') != row['matchingFileHash']
                or (row['status'] == 'clean' and row['nativeExit'] != 0)):
                return failure
        clean = all(row['status'] == 'clean' for row in fixtures)
        if not (rc == 0 and clean and status == 'passed_diagnostic_only'
                or rc == 1 and not clean and status == 'not_completed'
                or rc == 1 and status == 'definitions_changed'):
            return failure
        return dict(base | extra, status=status, nativeContainerExit=rc, fixtures=fixtures)
    except (ValueError, TypeError, KeyError, AttributeError):
        return failure


if __name__ == '__main__':
    raw_file, rc, context, image, commit, transport, manifest_file, serial, out = sys.argv[1:]
    with Path(raw_file).open('rb') as f:
        raw = f.read(2049)
    with Path(manifest_file).open('rb') as f:
        manifest = f.read(257)
    if not 0 < len(manifest) <= 256:
        raise SystemExit(2)
    value = project(raw, int(rc), context, image, commit, transport, manifest, serial)
    Path(out).write_text(json.dumps(value, sort_keys=True) + '\n')
    raise SystemExit(0 if value['status'] == 'passed_diagnostic_only' else 1)
