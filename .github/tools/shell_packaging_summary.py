"""Print only reserved categories from the exact failing packaging attempt."""
import json
import os
from pathlib import Path
import stat
import subprocess

SUITES = ('layout', 'volcano', 'settings', 'workspace', 'journeys', 'media_hc', 'operations_hc')
SCOPES = {*SUITES, 'media_hc-missing-producer', 'operations_hc-missing-producer', 'operations_hc-private-retention',
          'budget', 'exclusion-metadata-budget'}


def summary(row, source, tree, head, run, attempt):
    if (row.get('packagingComplete') is not False or row.get('shard') != 0
            or (row.get('sourceCommit'), row.get('sourceTree'), row.get('requestedHead'),
                str(row.get('runId')), str(row.get('attempt'))) != (source, tree, head, run, attempt)):
        raise ValueError
    entries = row.get('packagingErrors')
    if type(entries) is not list or not 0 < len(entries) <= len(SCOPES):
        raise ValueError
    counts = {}
    for item in entries:
        if type(item) is not dict or set(item) != {'scope', 'rejectedProducerCount'}:
            raise ValueError
        scope, count = item['scope'], item['rejectedProducerCount']
        if type(scope) is not str or scope not in SCOPES or scope in counts or type(count) is not int or not 0 < count <= 65536:
            raise ValueError
        counts[scope] = count
    return ', '.join(f'{scope}={count}' for scope, count in sorted(counts.items()))


def main():
    try:
        path = Path('.artifacts/shell-png/00/provenance.json')
        if path.resolve() != path.absolute():
            raise ValueError
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise ValueError
            data = stream.read(512 * 1024 + 1)
        if len(data) > 512 * 1024:
            raise ValueError
        git = lambda item: subprocess.check_output(['git', 'rev-parse', item], timeout=5,
                                                    stderr=subprocess.DEVNULL, text=True).strip()
        result = summary(json.loads(data), git('HEAD'), git('HEAD^{tree}'),
                         os.environ['SHELL_REQUESTED_HEAD'], os.environ['GITHUB_RUN_ID'],
                         os.environ['GITHUB_RUN_ATTEMPT'])
    except (ValueError, OSError, KeyError, TypeError, RecursionError, AttributeError, subprocess.SubprocessError):
        result = 'unavailable'
    print('Shell PNG packaging categories: ' + result)


if __name__ == '__main__':
    main()
