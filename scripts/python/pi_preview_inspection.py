"""Offline checks on separately trusted inputs; no runtime or signing adapters."""
import hashlib
import json
import re

from .pi_preview_status import canonical, unique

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


INSTANCE = ('artifact_digest', 'config_digest', 'platform', 'launch_digest', 'mount_digest')


def role_registrations(revision, platform, policies, images, envelopes, verify, routes):
    """Prepare both role records only after joint verified promotion. Does not persist them."""
    manifest = promote(revision, platform, policies, images, envelopes, verify)
    require(fields(routes, 'frontend api'))
    result = {}
    for role in ROLES:
        require(fields(routes[role], 'route_digest network_digest port launch_digest mount_digest'))
        # promote verified the hash and strict OCI structure of these immutable bytes.
        image = json.loads(images[role][1].decode(), object_pairs_hook=unique)
        result[role] = dict(routes[role], artifact_digest=manifest['components'][role],
                            config_digest=image['config']['digest'][7:], platform=platform.replace('/', '-'))
    validate_registration(result)
    return manifest, result


def validate_registration(roles):
    require(fields(roles, 'frontend api'))
    for r in roles.values():
        require(fields(r, 'route_digest network_digest port artifact_digest config_digest platform launch_digest mount_digest'))
        require(all(hex_value(v, 64) for k, v in r.items() if k.endswith('_digest')))
        require(type(r['port']) is int and 1 <= r['port'] <= 65535)
        require(isinstance(r['platform'], str) and re.fullmatch(r'[a-z][a-z0-9-]{2,47}', r['platform']))


def inspection_deadline(registration, before, after, *, started_at, now, membership_expires_at):
    """Compare two detached snapshots. Clock and lease are external to the wire snapshots."""
    require(fields(registration, 'roles generation_digest policy_revision lease_end'))
    validate_registration(registration['roles'])
    require(all(type(t) is int and 0 <= t <= 2**53 for t in (started_at, now, membership_expires_at, registration['lease_end'])))
    deadline = min(started_at + 300, membership_expires_at, registration['lease_end'])
    require(started_at <= now < deadline)
    for snap in (before, after):
        require(fields(snap, 'schema_version generation stream roles'))
        require(type(snap['schema_version']) is int and snap['schema_version'] == 1)
        gen = snap['generation']
        require(fields(gen, 'boot daemon deployment policy trust routing') and all(hex_value(v, 64) for v in gen.values()))
        require(hashlib.sha256(canonical(gen)).hexdigest() == registration['generation_digest']
                and gen['policy'] == registration['policy_revision'])
        stream = snap['stream']
        require(fields(stream, 'epoch cursor complete') and stream['complete'] is True
                and hex_value(stream['epoch'], 64) and type(stream['cursor']) is int and 0 <= stream['cursor'] <= 2**53)
        require(fields(snap['roles'], 'frontend api'))
        for role, approved in registration['roles'].items():
            obs = snap['roles'][role]
            require(fields(obs, 'route_digest complete simple_service backends instances')
                    and obs['route_digest'] == approved['route_digest']
                    and obs['complete'] is True and obs['simple_service'] is True)
            for key in ('backends', 'instances'):
                require(type(obs[key]) is list and len(obs[key]) == 1)
            backend, instance = obs['backends'][0], obs['instances'][0]
            require(fields(instance, 'instance_digest running ' + ' '.join(INSTANCE))
                    and hex_value(instance['instance_digest'], 64) and instance['running'] is True
                    and all(instance[k] == approved[k] for k in INSTANCE))
            require(fields(backend, 'instance_digest network_digest port') and type(backend['port']) is int
                    and backend['port'] == approved['port'] and backend['network_digest'] == approved['network_digest']
                    and backend['instance_digest'] == instance['instance_digest'])
    require(before == after)
    return deadline
