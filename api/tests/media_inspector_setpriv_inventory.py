"""Bind the isolated upstream setpriv build to the image inventory."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys


LOCK_PATH = Path('/usr/local/share/base2/media-inspector-runtime.lock.json')
BOM_PATH = LOCK_PATH.with_name('setpriv.bom.json')
BINARY = Path('/usr/bin/setpriv')


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def record(source):
    lock = json.loads(LOCK_PATH.read_text())['setpriv']
    version = lock['version']
    assert digest(source) == lock['sha256'], 'util-linux source changed'
    actual = subprocess.check_output([str(BINARY), '--version'], text=True).strip()
    assert actual == f'setpriv from util-linux {version}', 'Wrong actual setpriv build'
    provenance = {
        'bomFormat': 'CycloneDX', 'specVersion': '1.6', 'version': 1,
        'components': [{
            'type': 'application', 'name': 'util-linux', 'version': version,
            'bom-ref': f'pkg:generic/util-linux@{version}',
            'purl': f'pkg:generic/util-linux@{version}',
            'cpe': f'cpe:2.3:a:kernel:util-linux:{version}:*:*:*:*:*:*:*',
            'hashes': [{'alg': 'SHA-256', 'content': digest(BINARY)}],
            'externalReferences': [{
                'type': 'distribution', 'url': lock['url'],
                'hashes': [{'alg': 'SHA-256', 'content': lock['sha256']}],
            }],
        }],
    }
    BOM_PATH.write_text(json.dumps(provenance, sort_keys=True) + '\n')


def verify(exported, enriched):
    source, = json.loads(exported.read_text())['components']
    components = json.loads(enriched.read_text())['components']
    matches = [item for item in components if item.get('name') == 'util-linux']
    assert matches, 'Inventory omitted the actual util-linux build'
    for item in matches:
        assert all(item.get(key) == source[key] for key in ('version', 'cpe', 'purl'))
        props = {prop['name']: prop['value'] for prop in item.get('properties', [])}
        assert props['syft:package:foundBy'] == 'sbom-cataloger'
        assert any(key.endswith(':path') and value == str(BOM_PATH) for key, value in props.items())
    assert any(item.get('type') == 'file' and item.get('name') == str(BOM_PATH) and
               {'alg': 'SHA-256', 'content': digest(exported)} in item.get('hashes', [])
               for item in components), 'Inventory omitted the setpriv provenance digest'
    print('Verified that the scanner inventory includes the upstream setpriv identity and source manifest')


if __name__ == '__main__':
    if sys.argv[1] == 'record':
        record(Path(sys.argv[2]))
    elif sys.argv[1] == 'verify':
        verify(Path(sys.argv[2]), Path(sys.argv[3]))
    else:
        raise SystemExit('Expected record or verify')
