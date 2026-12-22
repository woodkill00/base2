"""Explicit, read-only coordinator transport. No operation runs at import time."""
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import selectors
import shlex
import stat
import subprocess
import time

PROTOCOL = 'project-preview-status-v1'
LIMIT = 65536
TIMEOUT = 10
ROOT = Path(__file__).resolve().parents[2]


class StatusError(ValueError):
    """Only local fixed codes are returned to the CLI."""


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate')
        result[key] = value
    return result


def validate(exit_code, raw, request):
    if exit_code not in (0, 2):
        raise StatusError('STATUS_TRANSPORT_FAILED')
    try:
        if len(raw) > LIMIT:
            raise ValueError
        reply = json.loads(raw.decode('utf-8'), object_pairs_hook=unique)
        common = dict(execution_authority=False, provider_calls=0, vault_reads=0)
        if exit_code == 2:
            code = reply.get('error_code') if isinstance(reply, dict) else None
            if isinstance(code, str) and re.fullmatch(r'[A-Z][A-Z0-9_]{0,95}', code):
                expected = dict(common, schema_version=1, status='refused', error_code=code)
                if canonical(reply) == canonical(expected):
                    raise StatusError('COORDINATOR_REFUSED')
        else:
            expected = dict(request, **common, status='ok', error_code='COORDINATOR_STATUS_OK',
                            protocol_revision=PROTOCOL, installed_source_revision=None,
                            preview_state='unknown', request_digest=hashlib.sha256(canonical(request)).hexdigest())
            if canonical(reply) == canonical(expected):
                return
    except StatusError:
        raise
    except (ValueError, RecursionError):
        pass
    raise StatusError('STATUS_INVALID_RESPONSE')


def private_path(value, secret=False):
    path = Path(value).expanduser()
    if not path.is_absolute() or path.resolve() != path or path.is_relative_to(ROOT):
        raise StatusError('ENROLLMENT_UNAVAILABLE')
    info = path.stat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
            or info.st_mode & (0o077 if secret else 0o022)):
        raise StatusError('ENROLLMENT_UNAVAILABLE')
    return path


def ssh_args(config_path, alias):
    # Translate only single-host data fields. Never execute config directives.
    path = private_path(config_path, secret=True)
    with path.open('rb') as stream:
        raw = stream.read(8193)
    if len(raw) > 8192:
        raise StatusError('ENROLLMENT_UNAVAILABLE')
    options = {}
    fixed = {'identitiesonly': 'yes', 'identityagent': 'none', 'batchmode': 'yes',
             'stricthostkeychecking': 'yes', 'globalknownhostsfile': '/dev/null',
             'updatehostkeys': 'no', 'controlmaster': 'no', 'controlpath': 'none',
             'forwardagent': 'no', 'clearallforwardings': 'yes', 'requesttty': 'no'}
    fields = {'host', 'hostname', 'user', 'identityfile', 'userknownhostsfile',
              'hostkeyalias', 'hostkeyalgorithms', 'connecttimeout', 'port'}
    for line in raw.decode().splitlines():
        words = shlex.split(line, comments=True)
        if not words:
            continue
        key = words[0].lower()
        if (len(words) != 2 or key in options or key not in fields | fixed.keys()
                or (not options and key != 'host')):
            raise StatusError('ENROLLMENT_UNAVAILABLE')
        options[key] = words[1]
    if options.get('host') != alias or any(options.get(k) != v for k, v in fixed.items()):
        raise StatusError('ENROLLMENT_UNAVAILABLE')
    args = ['/usr/bin/ssh', '-F', '/dev/null', '-T', '-x']
    for key in ('hostname', 'user', 'hostkeyalias', 'hostkeyalgorithms'):
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.,:@_-]*', options[key]):
            raise StatusError('ENROLLMENT_UNAVAILABLE')
        args.extend(['-o', key + '=' + options[key]])
    for key in ('identityfile', 'userknownhostsfile'):
        p = private_path(options[key], secret=key == 'identityfile')
        if not re.fullmatch(r'/[A-Za-z0-9_./-]+', str(p)):
            raise StatusError('ENROLLMENT_UNAVAILABLE')
        args.extend(['-o', key + '=' + str(p)])
    for key, value in fixed.items():
        args.extend(['-o', key + '=' + value])
    timeout = int(options['connecttimeout'])
    port = int(options.get('port', '22'))
    if not 1 <= timeout <= 120 or not 1 <= port <= 65535:
        raise StatusError('ENROLLMENT_UNAVAILABLE')
    return args + ['-o', 'PreferredAuthentications=publickey', '-o', 'ConnectionAttempts=1',
                   '-o', f'ConnectTimeout={min(timeout, TIMEOUT)}', '-p', str(port), '--', alias, PROTOCOL]


def exchange(args, payload):
    deadline = time.monotonic() + TIMEOUT
    with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, env={'LC_ALL': 'C'}) as proc:
        try:
            proc.stdin.write(payload)
            proc.stdin.close()
            output = bytearray()
            with selectors.DefaultSelector() as poll:
                poll.register(proc.stdout, selectors.EVENT_READ)
                while time.monotonic() < deadline and poll.select(max(0, deadline - time.monotonic())):
                    chunk = os.read(proc.stdout.fileno(), min(8192, LIMIT + 1 - len(output)))
                    if not chunk:
                        return proc.wait(timeout=max(0, deadline - time.monotonic())), bytes(output)
                    output.extend(chunk)
                    if len(output) > LIMIT:
                        raise StatusError('STATUS_INVALID_RESPONSE')
            raise StatusError('STATUS_TIMEOUT')
        except subprocess.TimeoutExpired:
            raise StatusError('STATUS_TIMEOUT') from None
        finally:
            if proc.poll() is None:
                proc.kill()


def check(config, enrollment, revision):
    if not enrollment or not revision:
        raise StatusError('ENROLLMENT_UNAVAILABLE')
    if not re.fullmatch('[a-f0-9]{64}', revision):
        raise StatusError('STATUS_INVALID_POLICY_REFERENCE')
    try:
        args = ssh_args(enrollment, config['SSH_ALIAS'])
    except (OSError, ValueError, KeyError, RuntimeError):
        raise StatusError('ENROLLMENT_UNAVAILABLE') from None
    request = dict(schema_version=2, action='coordinator-status', request_id='status-'+secrets.token_hex(12),
                   project_id=config['PROJECT'], profile_id=config['PROFILE'], policy_revision=revision)
    try:
        rc, raw = exchange(args, canonical(request))
    except OSError:
        raise StatusError('STATUS_TRANSPORT_FAILED') from None
    validate(rc, raw, request)
