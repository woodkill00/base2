"""Offline in-toto statement profile with mandatory authentication and revocation adapters."""
import hashlib
import json

from .pi_preview_inspection import fields, require
from .pi_preview_status import unique


def verified_claims(bundle, policy, *, authenticate, check_current):
    require(type(bundle) is bytes and 0 < len(bundle) <= 1024 * 1024)
    body, signer = authenticate(bundle)
    require(type(body) is bytes and 0 < len(body) <= 1024 * 1024)
    require(signer == policy['signer'])
    require(check_current(signer, policy['workflow_digest']) is None)
    statement = json.loads(body.decode('utf-8'), object_pairs_hook=unique)
    require(fields(statement, '_type subject predicateType predicate'))
    require(statement['_type'] == 'https://in-toto.io/Statement/v1')
    require(statement['predicateType'] == 'urn:base2:offline-build:v1')
    predicate = statement['predicate']
    require(fields(predicate, 'workflow_digest role revision platform inputs_digest'))
    require(all(predicate[key] == policy[key] for key in predicate))
    manifest_digest = hashlib.sha256(policy['manifest_bytes']).hexdigest()
    require(statement['subject'] == [{'name':policy['role'], 'digest':{'sha256':manifest_digest}}])
    return {key:predicate[key] for key in ('role','revision','platform','inputs_digest')} | {
        'builder':policy['builder'], 'manifest_digest':manifest_digest}


def authenticate_dsse(bundle, public_key, signer):
    """Verify a single Ed25519 DSSE signature using a separately pinned key and identity."""
    import base64
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    require(isinstance(public_key, Ed25519PublicKey))
    require(type(bundle) is bytes and 0 < len(bundle) <= 1024 * 1024)
    envelope = json.loads(bundle.decode('utf-8'), object_pairs_hook=unique)
    require(fields(envelope, 'payloadType payload signatures'))
    require(envelope['payloadType'] == 'application/vnd.in-toto+json')
    signatures = envelope['signatures']
    require(type(signatures) is list and len(signatures) == 1 and fields(signatures[0], 'sig'))
    payload = base64.b64decode(envelope['payload'], validate=True)
    signature = base64.b64decode(signatures[0]['sig'], validate=True)
    kind = envelope['payloadType'].encode('ascii')
    message = b' '.join((b'DSSEv1', str(len(kind)).encode(), kind, str(len(payload)).encode(), payload))
    public_key.verify(signature, message)
    return payload, signer


def verify_registered_builds(plan, policies, bundles, keys, check_current):
    """Revalidate both protected DSSE records against the loaded registration."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    require(all(fields(mapping, 'frontend api') for mapping in
                (plan['builds'], policies, bundles, keys, plan['manifest']['components'])))
    require(all(isinstance(key, Ed25519PublicKey) for key, _ in keys.values()))
    require(len({key.public_bytes_raw() for key, _ in keys.values()}) == 2)
    manifest = plan['manifest']
    for role in ('frontend', 'api'):
        build = plan['builds'][role]
        policy = policies[role]
        require(build['role'] == role and policy['role'] == role)
        require(build['identity_digest'] == policy['builder'])
        require(build['workflow_digest'] == policy['workflow_digest'])
        require(build['revision'] == manifest['revision'] == policy['revision'])
        require(build['artifact_digest'] == manifest['components'][role])
        public_key, signer = keys[role]
        require(policy.get('key_digest') == hashlib.sha256(public_key.public_bytes_raw()).hexdigest())
        claims = verified_claims(bundles[role], policy,
            authenticate=lambda raw: authenticate_dsse(raw, public_key, signer),
            check_current=check_current)
        require(claims['manifest_digest'] == build['artifact_digest'])
