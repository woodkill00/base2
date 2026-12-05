"""Retain safe per-attempt Compose setup receipts without changing retry policy."""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from .release_process_evidence import identity

LIMIT = 65536
CATEGORIES = (
    (rb'toomanyrequests|rate exceeded|429 Too Many Requests|quota exceeded', 'registry-quota'),
    (rb'504 Gateway Timeout|context deadline exceeded|server didn.t respond in time', 'upstream-timeout'),
    (rb'pull access denied|manifest unknown|no such image', 'image-unavailable'),
    (rb'could not resolve host|no such host|temporary failure in name resolution', 'dns-unavailable'),
    (rb'Cannot connect to the Docker daemon|docker: command not found', 'docker-unavailable'),
)
OPERATIONS = {
    'start': 'compose-up-build',
    'initial-cleanup': 'compose-down-before-test',
    'retry-cleanup': 'compose-down-before-retry',
    'final-cleanup': 'compose-down-after-test',
}


def tail(stream):
    result = b''
    for data in iter(lambda: stream.read(16384), b''):
        result = (result + data)[-LIMIT:]
    return result


def stamp(value):
    out = datetime.fromisoformat(value.replace('Z','+00:00'))
    if out.utcoffset() is None:
        raise ValueError('unstamped-operation')
    return out.astimezone(timezone.utc)


def receipt(binding, operation, attempt, code, started, finished, raw):
    cmd = OPERATIONS[operation]
    low, high = stamp(started), stamp(finished)
    valid_attempt = type(attempt) is int and (1 <= attempt <= 20 or attempt == 0 and operation == 'final-cleanup')
    if not valid_attempt or type(code) is not int or not 0 <= code <= 255 or high < low:
        raise ValueError('invalid-compose-operation')
    reason = 'completed' if code == 0 else next(
        (name for pattern, name in CATEGORIES if re.search(pattern, raw[-LIMIT:], re.I)),
        'unclassified',
    )
    return {
        **binding, 'schemaVersion': 1, 'operation': operation, 'commandId': cmd,
        'composeAttempt': attempt or None, 'startedAt': low.isoformat(), 'finishedAt': high.isoformat(),
        'exitCode': code, 'outcome': 'success' if code == 0 else 'failure', 'category': reason,
    }


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('operation',choices=OPERATIONS)
    parser.add_argument('--attempt',required=True,type=int)
    parser.add_argument('--exit-code',required=True,type=int)
    parser.add_argument('--started',required=True)
    parser.add_argument('--finished',required=True)
    parser.add_argument('--out',required=True,type=Path)
    a=parser.parse_args()
    def git(*args):
        return subprocess.check_output(['git',*args],stderr=subprocess.DEVNULL,text=True,timeout=10).strip()
    try:
        source=git('rev-parse','HEAD')
        binding=identity(source,git('rev-parse','HEAD^{tree}'),int(os.environ['GITHUB_RUN_ID']),int(os.environ['GITHUB_RUN_ATTEMPT']))
        row=receipt(binding,a.operation,a.attempt,a.exit_code,a.started,a.finished,tail(sys.stdin.buffer))
        with a.out.open('a',encoding='utf-8') as f:
            f.write(json.dumps(row,sort_keys=True)+'\n')
    except (OSError,ValueError,KeyError,subprocess.SubprocessError):
        print('Compose startup evidence unavailable; use the provider step status.',file=sys.stderr)
        return 1
    print(row['commandId'],row['composeAttempt'],row['category'],row['exitCode'])
    return 0


if __name__=='__main__':
    raise SystemExit(main())
