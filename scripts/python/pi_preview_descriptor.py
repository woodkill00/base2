"""Offline Base2 release descriptor. No URLs, secrets, authority or key discovery."""

import base64
import hashlib
import json
import re

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from .pi_preview_build_statement import authenticate_dsse
from .pi_preview_status import canonical, unique

MEDIA = 'application/vnd.in-toto+json'
KIND = 'urn:base2:preview-archive:v1'
FIELDS = {'source', 'tree', 'site', 'profile_sha256', 'manifest_sha256',
          'payload_sha256', 'size', 'issued', 'expires'}


def _statement(claims):
    if type(claims) is not dict or set(claims) != FIELDS:
        raise ValueError('invalid descriptor fields')
    for field in ('source', 'tree', 'profile_sha256', 'manifest_sha256', 'payload_sha256'):
        length = 40 if field in ('source', 'tree') else 64
        if type(claims[field]) is not str or not re.fullmatch('[a-f0-9]{%d}' % length, claims[field]):
            raise ValueError('invalid descriptor digest')
    if (claims['site'] not in ('base2-obsidian', 'ember-studio')
            or any(type(claims[k]) is not int for k in ('issued', 'expires', 'size'))
            or not 0 < claims['size'] <= 2**30
            or not 0 < claims['issued'] < claims['expires'] <= 2**53
            or claims['expires'] - claims['issued'] > 3600):
        raise ValueError('invalid descriptor scope')
    return canonical({'_type': 'https://in-toto.io/Statement/v1',
                      'subject': [{'name': 'site.tar', 'digest': {'sha256': claims['payload_sha256']}}],
                      'predicateType': KIND, 'predicate': claims})


def issue(claims, private_key):
    """Caller owns signing policy. Rehearsals use a disposable test key."""
    if not isinstance(private_key, Ed25519PrivateKey):
        raise ValueError('invalid signing key')
    body = _statement(claims)
    kind = MEDIA.encode()
    message = b' '.join((b'DSSEv1', str(len(kind)).encode(), kind, str(len(body)).encode(), body))
    return canonical({'payloadType': MEDIA, 'payload': base64.b64encode(body).decode(),
                      'signatures': [{'sig': base64.b64encode(private_key.sign(message)).decode()}]})


def verify(bundle, *, public_key, now, expected, artifact_digest):
    """Supply independent trusted claims, pinned current key, time and approved request hash."""
    if (type(bundle) is not bytes or not 0 < len(bundle) <= 16384
            or hashlib.sha256(bundle).hexdigest() != artifact_digest):
        raise ValueError('descriptor mismatch')
    try:
        if canonical(json.loads(bundle, object_pairs_hook=unique)) != bundle:
            raise ValueError('noncanonical envelope')
        body, _ = authenticate_dsse(bundle, public_key, KIND)
    except (InvalidSignature, TypeError, ValueError, RecursionError) as exc:
        raise ValueError('invalid signed envelope') from exc
    if body != _statement(expected):
        raise ValueError('release scope mismatch')
    if type(now) is not int or not expected['issued'] <= now < expected['expires']:
        raise ValueError('outside release window')
    return expected.copy()


def stage(bundle, stream, *, destination, **policy):
    """Verify before consuming payload bytes. Never unpack or execute an archive."""
    from .pi_preview_payload import verify_payload
    claims = verify(bundle, **policy)
    return verify_payload(stream, expected_size=claims['size'],
                          expected_sha256=claims['payload_sha256'], destination=destination)
