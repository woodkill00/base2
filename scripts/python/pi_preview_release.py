"""Offline packaging and private marker projection for the staged health producer."""
import hashlib
import json
import re

from .pi_preview_status import canonical, unique

IMAGE = 'application/vnd.oci.image.manifest.v1+json'
CONFIG = 'application/vnd.oci.image.config.v1+json'
ROLES = {'frontend', 'api'}


def hex_value(value, width):
    return isinstance(value, str) and re.fullmatch(f'[0-9a-f]{{{width}}}', value) is not None


def descriptor(value, media_type):
    return (isinstance(value, dict) and value.get('mediaType') == media_type
            and isinstance(value.get('digest'), str)
            and re.fullmatch(r'sha256:[0-9a-f]{64}', value['digest']) is not None
            and type(value.get('size')) is int and value['size'] >= 0)


def component_digest(expected, raw):
    """Verify bytes selected by trusted build provenance for the intended role/platform."""
    if (not descriptor(expected, IMAGE) or type(raw) is not bytes
            or not 0 < len(raw) <= 4 * 1024 * 1024 or expected['size'] != len(raw)):
        raise ValueError('invalid OCI image descriptor')
    actual = hashlib.sha256(raw).hexdigest()
    if expected['digest'] != 'sha256:' + actual:
        raise ValueError('OCI image manifest digest mismatch')
    try:
        doc = json.loads(raw.decode('utf-8'), object_pairs_hook=unique)
    except (ValueError, RecursionError):
        raise ValueError('invalid OCI image manifest JSON') from None
    if (not isinstance(doc, dict) or type(doc.get('schemaVersion')) is not int
            or doc['schemaVersion'] != 2 or doc.get('mediaType') != IMAGE
            or 'artifactType' in doc or 'manifests' in doc or not descriptor(doc.get('config'), CONFIG)
            or not isinstance(doc.get('layers'), list)):
        raise ValueError('invalid OCI image manifest')
    for layer in doc['layers']:
        media = layer.get('mediaType') if isinstance(layer, dict) else None
        if media not in ('application/vnd.oci.image.layer.v1.tar',
                         'application/vnd.oci.image.layer.v1.tar+gzip',
                         'application/vnd.oci.image.layer.v1.tar+zstd') or not descriptor(layer, media):
            raise ValueError('unsupported OCI image layer')
    return actual


def build_manifest(revision, components):
    """Each role supplies its registered descriptor and original (unmodified) OCI bytes."""
    if not hex_value(revision, 40) or not isinstance(components, dict) or components.keys() != ROLES:
        raise ValueError('invalid release inputs')
    return dict(schema_version=1, kind='base2-oci-release-v1', revision=revision,
                components={role: component_digest(*components[role]) for role in sorted(ROLES)})


def marker(manifest, *, registered_revision, registered_digest, ready):
    """Return HTTP status and canonical body for an eventual protected adapter."""
    if (type(ready) is not bool or not hex_value(registered_revision, 40)
            or not hex_value(registered_digest, 64) or not isinstance(manifest, dict)
            or manifest.keys() != {'schema_version','kind','revision','components'}
            or type(manifest['schema_version']) is not int or manifest['schema_version'] != 1
            or manifest['kind'] != 'base2-oci-release-v1' or manifest['revision'] != registered_revision
            or not isinstance(manifest['components'], dict) or manifest['components'].keys() != ROLES
            or not all(hex_value(v, 64) for v in manifest['components'].values())
            or hashlib.sha256(canonical(manifest)).hexdigest() != registered_digest):
        raise ValueError('invalid release marker binding')
    return (200 if ready else 503), canonical(dict(ready=ready, revision=registered_revision,
                                                    artifact_digest=registered_digest))


def protected_response(manifest, *, registered_revision, registered_digest, ready):
    """HTTP/1.1 framing for a private measurement responder after role readiness checks."""
    status, body = marker(manifest, registered_revision=registered_revision,
                          registered_digest=registered_digest, ready=ready)
    reason = b'200 OK' if status == 200 else b'503 Service Unavailable'
    return (b'HTTP/1.1 ' + reason + b'\r\nContent-Type: application/json\r\n'
            b'Cache-Control: no-store\r\nConnection: close\r\nContent-Length: '
            + str(len(body)).encode('ascii') + b'\r\n\r\n' + body)


def readiness_response(role, manifest, *, registered_revision, registered_digest,
                       probe, index_digest=None):
    """Private adapter over a fixed local index reader or API startup probe."""
    if role == 'frontend' and hex_value(index_digest, 64):
        index = probe()
        ready = (type(index) is bytes and 0 < len(index) <= 1048576
                 and hashlib.sha256(index).hexdigest() == index_digest)
    elif role == 'api' and index_digest is None:
        status, payload = probe()
        if (type(payload) is not dict or payload.get('service') != 'api'
                or type(payload.get('ok')) is not bool or type(status) is not int
                or status != (200 if payload['ok'] else 503)):
            raise ValueError('invalid local readiness')
        checks, components = payload.get('checks'), payload.get('components')
        if (type(checks) is not dict or type(components) is not dict
                or set(checks) != {'database','schema','redis','celery'}
                or any(type(v) is not dict or type(v.get('required')) is not bool
                       for v in [*checks.values(), *components.values()])
                or any(type(v.get('ok')) is not bool for v in checks.values())
                or not all(checks[k]['required'] for k in ('database','schema','redis'))):
            raise ValueError('invalid local checks')
        ready = (all(v['ok'] for v in checks.values() if v['required'])
                 and all(v.get('status') == 'ready' for v in components.values() if v['required']))
        if ready != payload['ok']:
            raise ValueError('inconsistent local checks')
    else:
        raise ValueError('invalid readiness role or pin')
    return protected_response(manifest, registered_revision=registered_revision,
                              registered_digest=registered_digest, ready=ready)
