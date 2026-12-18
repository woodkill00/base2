"""Opt-in preview configuration. Only explicit status may contact the enrolled coordinator."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import stat

PREFIX = 'PI_PREVIEW_'
FIELDS = {'ENABLED', 'PROJECT', 'SSH_ALIAS', 'PROFILE'}
LIMIT = 262144
IDENTIFIER = re.compile(r'[a-z][a-z0-9-]{2,47}\Z')
ALIAS = re.compile(r'[A-Za-z][A-Za-z0-9_-]{0,63}\Z')


class ConfigurationError(ValueError):
    """Only fixed codes, never input values, cross the output boundary."""


def read_config(path: Path) -> str:
    try:
        # Native Windows reading is not enabled until no-follow semantics are tested.
        if not hasattr(os, 'O_NOFOLLOW'):
            raise ConfigurationError('PLATFORM_NOT_VALIDATED')
        if path.is_symlink() or path.parent.absolute().resolve() != path.parent.absolute():
            raise ConfigurationError('CONFIG_PATH_UNSAFE')
        absolute = path.absolute()
        if '..' in absolute.parts or not absolute.name:
            raise ConfigurationError('CONFIG_PATH_UNSAFE')
        # Pin each ancestor by descriptor: a directory swap after the precheck
        # must not redirect this reader through a newly introduced symlink.
        directory_fd = os.open(absolute.anchor, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            for part in absolute.parts[1:-1]:
                child_fd = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                                   dir_fd=directory_fd)
                os.close(directory_fd)
                directory_fd = child_fd
            fd = os.open(absolute.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                         dir_fd=directory_fd)
        finally:
            os.close(directory_fd)
        with os.fdopen(fd, 'rb') as stream:
            before = os.fstat(stream.fileno())
            if not stat.S_ISREG(before.st_mode) or before.st_size > LIMIT:
                raise ConfigurationError('CONFIG_FILE_UNSAFE')
            raw = stream.read(LIMIT + 1)
            after = os.fstat(stream.fileno())
            if len(raw) > LIMIT or (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
                after.st_size, after.st_mtime_ns, after.st_ctime_ns
            ):
                raise ConfigurationError('CONFIG_CHANGED_OR_TOO_LARGE')
        return raw.decode('utf-8')
    except FileNotFoundError:
        return ''
    except (OSError, UnicodeError) as exc:
        raise ConfigurationError('CONFIG_UNREADABLE') from exc


def parse_config(text: str) -> dict[str, str] | None:
    values = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith('#'):
            continue
        # Detect malformed attempted preview assignments, including export syntax.
        if line.startswith('export '):
            line = line[7:].lstrip()
            if line.startswith(PREFIX):
                raise ConfigurationError('CONFIG_SYNTAX')
            continue
        if not line.startswith(PREFIX):
            continue
        key, sep, value = line.partition('=')
        name = key[len(PREFIX):]
        if not sep or name not in FIELDS:
            raise ConfigurationError('CONFIG_UNKNOWN_OR_MALFORMED_KEY')
        if name in values:
            raise ConfigurationError('CONFIG_DUPLICATE_KEY')
        values[name] = value
    enabled = values.get('ENABLED', 'false')
    if enabled not in ('true', 'false'):
        raise ConfigurationError('CONFIG_INVALID_ENABLE_FLAG')
    if enabled == 'false':
        return None
    if set(values) != FIELDS:
        raise ConfigurationError('CONFIG_REQUIRED_FIELDS_MISSING')
    for name, pattern in [('PROJECT', IDENTIFIER), ('PROFILE', IDENTIFIER), ('SSH_ALIAS', ALIAS)]:
        if not pattern.fullmatch(values[name]):
            raise ConfigurationError('CONFIG_INVALID_IDENTIFIER')
    return values


def inspect(action: str, path: Path) -> tuple[dict, int]:
    result = {'schema_version': 1, 'action': action, 'execution_authority': False,
              'connectivity_verified': False, 'provider_calls': 0, 'vault_reads': 0}
    try:
        config = parse_config(read_config(path))
        if config is None:
            result.update(status='disabled', code='PREVIEW_DISABLED')
            return result, 0 if action == 'doctor' else 2
        if action == 'doctor':
            result.update(status='configuration_valid', code='LOCAL_CONFIG_ONLY')
            return result, 0
        if action == 'status':
            if __package__:
                from . import pi_preview_status as transport
            else:
                import pi_preview_status as transport
            try:
                transport.check(config, os.getenv('BASE2_STATUS_SSH_CONFIG'),
                                os.getenv('BASE2_STATUS_POLICY_REVISION'))
            except transport.StatusError as exc:
                raise ConfigurationError(str(exc)) from None
            result.update(status='ok', code='COORDINATOR_STATUS_OK',
                          connectivity_verified=True, preview_state='unknown')
            return result, 0
        result.update(status='blocked', code='PRIVATE_CLIENT_INTEGRATION_REQUIRED')
        return result, 2
    except ConfigurationError as exc:
        result.update(status='refused', code=str(exc))
        return result, 2


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['doctor', 'plan', 'status', 'request-preview', 'request-teardown'])
    parser.add_argument('--env-file', type=Path, default=Path(__file__).resolve().parents[2] / '.env')
    args = parser.parse_args(argv)
    result, code = inspect(args.action, args.env_file)
    print(json.dumps(result, sort_keys=True))
    return code


if __name__ == '__main__':
    raise SystemExit(main())
