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
