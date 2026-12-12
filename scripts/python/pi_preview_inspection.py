"""Offline checks on separately trusted inputs; no runtime or signing adapters."""
import re

from .pi_preview_release import ROLES, build_manifest, hex_value


def require(valid):
    if not valid:
        raise ValueError('preview evidence rejected')


def fields(value, names):
    return type(value) is dict and value.keys() == set(names.split())


def promote(revision, platform, policies, images, envelopes, verify):
    """verify(role, bytes) must authenticate the envelope and return normalized claims."""
    require(isinstance(platform, str) and re.fullmatch(r'linux/[a-z0-9]+(/[a-z0-9]+)?', platform))
    require(fields(policies, 'frontend api') and fields(envelopes, 'frontend api'))
    manifest = build_manifest(revision, images)
    for role in ROLES:
        policy = policies[role]
        require(fields(policy, 'builder inputs_digest') and isinstance(policy['builder'], str)
                and policy['builder'] and hex_value(policy['inputs_digest'], 64))
        envelope = envelopes[role]
        require(type(envelope) is bytes and 0 < len(envelope) <= 1024 * 1024)
        claims = verify(role, envelope)
        expected = dict(role=role, revision=revision, platform=platform,
                        manifest_digest=manifest['components'][role], **policy)
        require(type(claims) is dict and claims == expected)
    return manifest


def inspection_deadline(registration, before, after, *, now):
    """Validate protected adapter snapshots; return the last admissible expiry."""
    require(fields(registration, 'generation lease_end roles') and fields(registration['roles'], 'frontend api'))
    require(type(now) is int and now >= 0 and type(registration['lease_end']) is int)
    require(hex_value(registration['generation'], 64))
    for snap in (before, after):
        require(fields(snap, 'generation epoch observed_at roles') and fields(snap['roles'], 'frontend api'))
        require(snap['generation'] == registration['generation'] and type(snap['epoch']) is int
                and snap['epoch'] >= 0 and type(snap['observed_at']) is int and snap['observed_at'] >= 0)
        for role in ROLES:
            approved = registration['roles'][role]
            require(fields(approved, 'route network launch manifest_digest')
                    and all(hex_value(v, 64) for v in approved.values()))
            obs = snap['roles'][role]
            require(fields(obs, 'winning_routes kind backends'))
            require(obs['winning_routes'] == [approved['route']] and obs['kind'] == 'direct')
            require(type(obs['backends']) is list and len(obs['backends']) == 1)
            backend = obs['backends'][0]
            require(fields(backend, 'instances networks') and backend['networks'] == [approved['network']])
            require(type(backend['instances']) is list and len(backend['instances']) == 1)
            member = backend['instances'][0]
            require(fields(member, 'instance_digest manifest_digest launch')
                    and hex_value(member['instance_digest'], 64)
                    and member['manifest_digest'] == approved['manifest_digest']
                    and member['launch'] == approved['launch'])
    require(before['epoch'] == after['epoch'] and before['roles'] == after['roles'])
    end = min(before['observed_at'] + 300, registration['lease_end'])
    require(before['observed_at'] <= after['observed_at'] <= now < end)
    return end
