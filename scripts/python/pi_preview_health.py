"""Offline Feature124 codec. No remote verb, endpoint selection or enrollment access."""
from dataclasses import dataclass
import hashlib
import json
import re
import secrets
import time

from .pi_preview_status import LIMIT, canonical, unique

PROTOCOL = 'project-preview-health-v1'
REQUEST = {'schema_version', 'action', 'request_id', 'project_id', 'profile_id',
           'preview_id', 'expected_revision', 'policy_revision'}
ID = r'[a-z][a-z0-9-]{2,47}'
FRESH = {
    'healthy': {'CHECKS_PASSED'},
    'unhealthy': {'CHECK_FAILED', 'REVISION_MISMATCH', 'ARTIFACT_MISMATCH'},
    'absent': {'VERIFIED_ABSENT'},
    'unknown': {'PROBE_UNAVAILABLE', 'PROBE_TIMEOUT', 'INTEGRITY_FAILURE'},
}
ZERO_AUTHORITY = dict(execution_authority=False, provider_calls=0, vault_reads=0)


class HealthError(ValueError):
    """Fixed local code. Never includes remote text."""


@dataclass(frozen=True)
class HealthResult:
    outcome: str
    reason: str


def require(condition):
    if not condition:
        raise HealthError('HEALTH_INVALID_RESPONSE')


def matches(value, pattern):
    return isinstance(value, str) and re.fullmatch(pattern, value) is not None


def timestamp(value):
    return type(value) is int and 0 <= value <= 2**53


def validate_request(req):
    if not (type(req) is dict and req.keys() == REQUEST
            and type(req['schema_version']) is int and req['schema_version'] == 3
            and req['action'] == 'preview-health'
            and all(matches(req[k], ID) for k in ('request_id', 'project_id', 'profile_id', 'preview_id'))
            and matches(req['expected_revision'], '[0-9a-f]{40}')
            and matches(req['policy_revision'], '[0-9a-f]{64}')):
        raise HealthError('HEALTH_INVALID_REQUEST')


def build_request(*, project_id, profile_id, preview_id, expected_revision, policy_revision, enabled=False):
    if enabled is not True:
        raise HealthError('HEALTH_DISABLED')
    req = dict(schema_version=3, action='preview-health', request_id='health-'+secrets.token_hex(12),
               project_id=project_id, profile_id=profile_id, preview_id=preview_id,
               expected_revision=expected_revision, policy_revision=policy_revision)
    validate_request(req)
    return req


def parse_response(request, exit_code, raw, *, now=None):
    """Decode bounded offline transport results; None exit denotes deadline expiration."""
    validate_request(request)
    if exit_code is None:
        raise HealthError('HEALTH_TIMEOUT')
    if type(exit_code) is not int or exit_code not in (0, 2):
        raise HealthError('HEALTH_TRANSPORT_FAILED')
    require(isinstance(raw, bytes) and 0 < len(raw) <= LIMIT)
    try:
        body = json.loads(raw.decode('utf-8'), object_pairs_hook=unique)
    except (ValueError, RecursionError):
        raise HealthError('HEALTH_INVALID_RESPONSE') from None
    require(type(body) is dict)
    if exit_code == 2:
        code = body.get('error_code')
        require(matches(code, '[A-Z][A-Z0-9_]{0,95}'))
        fixed = dict(ZERO_AUTHORITY, schema_version=1, status='refused', error_code=code)
        require(body.keys() == fixed.keys() and all(type(body[k]) is type(v) and body[k] == v for k,v in fixed.items()))
        raise HealthError('HEALTH_REFUSED')
    fixed = dict(request, **ZERO_AUTHORITY, protocol_revision=PROTOCOL, status='ok',
                 error_code='HEALTH_EVIDENCE_READ', request_digest=hashlib.sha256(canonical(request)).hexdigest())
    require(body.keys() == fixed.keys() | {'outcome','reason','observed_revision','observed_at',
                                           'expires_at','evaluated_at','evidence_digest','producer'})
    require(all(type(body[k]) is type(v) and body[k] == v for k,v in fixed.items()))
    evaluated, start, end = (body[k] for k in ('evaluated_at','observed_at','expires_at'))
    now = int(time.time()) if now is None else now
    require(timestamp(evaluated) and timestamp(now))
    outcome, reason, rev = body['outcome'], body['reason'], body['observed_revision']
    require(type(outcome) is str and type(reason) is str)
    if body['evidence_digest'] is None:
        require(outcome == 'unknown' and reason in ('EVIDENCE_MISSING','EVIDENCE_UNAVAILABLE_OR_INVALID')
                and all(v is None for v in (start,end,rev,body['producer'])))
    else:
        require(matches(body['evidence_digest'], '[0-9a-f]{64}') and matches(body['producer'], ID)
                and timestamp(start) and timestamp(end) and 0 < end-start <= 300
                and (rev is None or matches(rev,'[0-9a-f]{40}')))
        if evaluated < start:
            require((outcome,reason) == ('unknown','CLOCK_UNCERTAIN'))
        elif evaluated >= end:
            require((outcome,reason) == ('stale','EVIDENCE_EXPIRED'))
        else:
            require(reason in FRESH.get(outcome, ()))
            require(outcome != 'healthy' or rev == request['expected_revision'])
            require(outcome != 'absent' or rev is None)
            require(reason != 'REVISION_MISMATCH' or rev is not None)
        if now < evaluated or now < start:
            return HealthResult('unknown','CLOCK_UNCERTAIN')
        if now >= end:
            return HealthResult('stale','EVIDENCE_EXPIRED')
    return HealthResult(outcome,reason)
