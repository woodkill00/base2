"""Emit and verify the standalone QPDF identity without masking default inventory."""
import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

VERSION = '12.4.3'
PURL = f'pkg:generic/qpdf@{VERSION}'
CPE = f'cpe:2.3:a:qpdf_project:qpdf:{VERSION}:*:*:*:*:*:*:*'
SOURCE_SHA = 'c65364f01a47bdbbe3347288fcb47974138192b780827ef815fc677429733563'
SOURCE_URL = f'https://github.com/qpdf/qpdf/releases/download/v{VERSION}/qpdf-{VERSION}.tar.gz'
BOM_PATH = '/usr/local/share/base2/qpdf.bom.json'
PAYLOAD = ('/usr/bin/base2-qpdf-preview', '/usr/local/lib/libqpdf.so.30.4.3', '/usr/local/lib/libqpdf.so.30')


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def write_bom(root, verified_source):
    assert sha(verified_source) == SOURCE_SHA, 'QPDF source digest mismatch'
    files = {name: sha(root / name.lstrip('/')) for name in PAYLOAD}
    if files[PAYLOAD[1]] != files[PAYLOAD[2]]:
        raise ValueError('Loaded QPDF SONAME payload does not match immutable library')
    document = {
        'bomFormat': 'CycloneDX', 'specVersion': '1.6', 'version': 1,
        'components': [{
            'type': 'library', 'bom-ref': PURL, 'name': 'qpdf',
            'version': VERSION, 'purl': PURL, 'cpe': CPE,
            'externalReferences': [{
                'type': 'distribution', 'url': SOURCE_URL,
                'hashes': [{'alg': 'SHA-256', 'content': SOURCE_SHA}],
            }],
            'properties': [
                {'name': 'base2:source:archiveSha256', 'value': SOURCE_SHA},
                *({'name': f'base2:file:sha256:{name}', 'value': digest}
                  for name, digest in sorted(files.items())),
            ],
        }],
    }
    path = root / BOM_PATH.lstrip('/')
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document, sort_keys=True) + '\n')


def props(component):
    return {prop['name']: prop['value'] for prop in component.get('properties', [])}


def identity(item):
    return (item.get('name'), item.get('version'), item.get('purl'),
            props(item).get('syft:package:type'))


def verify(root, raw, enriched, *, file_component_path=BOM_PATH, exported_bom=None):
    source_file = exported_bom or (root / BOM_PATH.lstrip('/'))
    source = json.loads(source_file.read_text())
    manifest = [x for x in source['components'] if x.get('purl') == PURL]
    assert len(manifest) == 1 and manifest[0].get('cpe') == CPE
    component = manifest[0]
    fields = props(component)
    assert fields['base2:source:archiveSha256'] == SOURCE_SHA
    assert component['externalReferences'] == [{
        'type': 'distribution', 'url': SOURCE_URL,
        'hashes': [{'alg': 'SHA-256', 'content': SOURCE_SHA}],
    }]
    for name in PAYLOAD:
        digest = fields[f'base2:file:sha256:{name}']
        assert len(digest) == 64 and set(digest) <= set('0123456789abcdef')
        if not exported_bom:  # The unprivileged runtime acceptance hashes these in CI.
            assert digest == sha(root / name.lstrip('/'))
    assert fields[f'base2:file:sha256:{PAYLOAD[1]}'] == fields[f'base2:file:sha256:{PAYLOAD[2]}']
    baseline = raw['components']
    components = enriched['components']
    assert baseline, 'Empty baseline inventory'
    assert not Counter(map(identity, baseline)) - Counter(map(identity, components))
    imported = [x for x in components if x.get('purl') == PURL]
    assert imported
    for item in imported:
        fields = props(item)
        assert item.get('version') == VERSION and item.get('cpe') == CPE
        assert fields.get('syft:package:foundBy') == 'sbom-cataloger'
        assert BOM_PATH in {value for name, value in fields.items()
                            if name.startswith('syft:location:') and name.endswith(':path')}
    assert any(x.get('type') == 'file' and x.get('name') == file_component_path and
               {'alg': 'SHA-256', 'content': sha(source_file)} in x.get('hashes', [])
               for x in components), 'Source manifest digest omitted'


if __name__ == '__main__':
    cli = argparse.ArgumentParser()
    cli.add_argument('root', type=Path)
    cli.add_argument('--source-archive', type=Path)
    cli.add_argument('--raw', type=Path)
    cli.add_argument('--enriched', type=Path)
    cli.add_argument('--directory-scan', action='store_true')
    cli.add_argument('--exported-bom', type=Path)
    args = cli.parse_args()
    if args.source_archive:
        write_bom(args.root, args.source_archive)
    else:
        path = str((args.root / BOM_PATH.lstrip('/')).resolve()) if args.directory_scan else BOM_PATH
        verify(args.root, json.loads(args.raw.read_text()), json.loads(args.enriched.read_text()),
               file_component_path=path, exported_bom=args.exported_bom)
        print('Source digest, both actual payload digests, raw inventory and imported QPDF identity verified')

