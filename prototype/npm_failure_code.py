"""Map one private npm install failure to a fixed, metadata-only stage code."""

from __future__ import annotations

import re
import sys
from pathlib import Path

_PHASES = {'root_node', 'react_node'}
_READ_CAP = 1024 * 1024
_CODES = re.compile(rb'(?m)^(?:npm (?:ERR!|error) code) ([A-Z0-9_]{2,48})[ \r]*$')
_LOCK_SYNC = re.compile(
    rb'(?mi)^npm (?:error|ERR!) .*?(?:in sync|package-lock\.json.*mismatch|'
    rb'can only install packages when|existing package-lock\.json)'
)
_FIXED = {
    'ERESOLVE': 'peer_resolution',
    'EINTEGRITY': 'integrity',
    'EBADENGINE': 'unsupported_engine',
    'E401': 'registry_access',
    'E403': 'registry_access',
    'E404': 'registry_missing',
    'E429': 'registry_rate_limit',
    'EAI_AGAIN': 'registry_dns',
    'ENOTFOUND': 'registry_dns',
    'ECONNREFUSED': 'registry_network',
    'ECONNRESET': 'registry_network',
    'ETIMEDOUT': 'registry_network',
    'ERR_SOCKET_TIMEOUT': 'registry_network',
    'SELF_SIGNED_CERT_IN_CHAIN': 'registry_tls',
    'UNABLE_TO_VERIFY_LEAF_SIGNATURE': 'registry_tls',
    'CERT_HAS_EXPIRED': 'registry_tls',
    'ENOSPC': 'runner_storage',
    'EACCES': 'runner_permissions',
    'EPERM': 'runner_permissions',
}


def code(log: bytes) -> str:
    matches = _CODES.findall(log)
    if not matches:
        return 'unknown'
    selected = matches[-1].decode('ascii')
    if selected == 'EUSAGE':
        return 'lockfile_sync' if _LOCK_SYNC.search(log) else 'usage'
    return _FIXED.get(selected, 'unknown')


def main() -> int:
    if len(sys.argv) != 3 or sys.argv[1] not in _PHASES:
        return 2
    phase, path = sys.argv[1], Path(sys.argv[2])
    try:
        with path.open('rb') as f:
            first = f.read(_READ_CAP)
            f.seek(0, 2)
            total = f.tell()
            if total > _READ_CAP:
                f.seek(max(_READ_CAP, total - _READ_CAP))
                data = first + b'\n' + f.read(_READ_CAP)
            else:
                data = first
    except OSError:
        data = b''
    print(f'{phase}_{code(data)}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
