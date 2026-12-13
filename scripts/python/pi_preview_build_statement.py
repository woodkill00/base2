"""Offline in-toto statement profile with mandatory authentication and revocation adapters."""
import hashlib
import json

from .pi_preview_inspection import fields, require
from .pi_preview_status import canonical, unique
from .pi_preview_release import IMAGE, component_digest, hex_value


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


def builder_commitment(policy):
    """Compute at independent review time and store outside the build evidence."""
    signer = policy['signer']
    require(fields(signer, 'issuer subject audience'))
    require(all(type(v) is str and v.strip() == v and v for v in signer.values()))
    require(all(hex_value(policy[k],64) for k in ('builder','key_digest','workflow_digest')))
    require(policy['role'] in ('frontend','api'))
    descriptor = {k:policy[k] for k in ('role','builder','signer','key_digest','workflow_digest')}
    return hashlib.sha256(canonical(descriptor)).hexdigest()


def verify_registered_builds(plan, policies, bundles, keys, check_current, *, approved, inputs, configs):

    """Revalidate both protected DSSE records against the loaded registration."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    require(all(fields(mapping, 'frontend api') for mapping in
                (plan['builds'], policies, bundles, keys, plan['manifest']['components'], approved, inputs, configs)))
    require(all(isinstance(key, Ed25519PublicKey) for key, _ in keys.values()))
    require(len({key.public_bytes_raw() for key, _ in keys.values()}) == 2)
    manifest = plan['manifest']
    for role in ('frontend', 'api'):
        build = plan['builds'][role]
        policy = policies[role]
        require(builder_commitment(policy) == approved[role])
        require(hex_value(policy['revision'],40) and hex_value(policy['inputs_digest'],64))
        require(inputs[role] == dict(platform=policy['platform'],inputs_digest=policy['inputs_digest']))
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
        raw = policy['manifest_bytes']
        require(type(raw) is bytes and 0 < len(raw) <= 65536)
        component_digest(dict(mediaType=IMAGE, size=len(raw), digest='sha256:'+build['artifact_digest']), raw)
        descriptor = json.loads(raw, object_pairs_hook=unique)['config']
        config = configs[role]
        require(type(config) is bytes and 0 < len(config) <= 65536 and len(config)==descriptor['size'])
        require(descriptor['digest'] == 'sha256:'+hashlib.sha256(config).hexdigest())
        doc = json.loads(config.decode('utf-8'), object_pairs_hook=unique)
        require(type(doc) is dict and doc.get('os') == 'linux')
        parts = policy['platform'].split('/')
        require(len(parts) in (2,3) and all(parts))
        require(parts[:2] == [doc['os'],doc.get('architecture')])
        require(doc.get('variant','') == (parts[2] if len(parts)==3 else ''))
