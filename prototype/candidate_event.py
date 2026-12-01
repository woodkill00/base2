#!/usr/bin/env python3
"""Admit GitHub candidate event identity using checked-out Git objects, never labels."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

_SHA = re.compile(r'[a-f0-9]{40}\Z')
_MAIN = 'refs/heads/main'


class CandidateRejected(ValueError):
    pass


def ensure(condition: bool) -> None:
    if not condition:
        raise CandidateRejected('candidate_identity_invalid')


def sha(value: object) -> str:
    ensure(isinstance(value, str) and _SHA.fullmatch(value) is not None and value != '0'*40)
    return value


def git(repo: Path, *args: str) -> str:
    return subprocess.check_output(
        ['git', *args], cwd=repo, text=True, stderr=subprocess.DEVNULL, timeout=30
    ).strip()


def require_object(repo: Path, revision: str) -> None:
    ensure(git(repo, 'cat-file', '-t', revision) == 'commit')


def authorizations(*, repo: Path, tested: str, event: str, payload: dict) -> dict:
    visited = sha(tested)
    ensure(isinstance(payload, dict))
    ensure(git(repo, 'rev-parse', 'HEAD') == visited)
    require_object(repo, visited)
    if event == 'pull_request':
        pr = payload['pull_request']
        ensure(pr['base']['ref'] == 'main')
        base, head = sha(pr['base']['sha']), sha(pr['head']['sha'])
        require_object(repo, base)
        require_object(repo, head)
        ensure(base != head)
        parents = git(repo, 'rev-list', '--parents', '-n', '1', visited).split()
        ensure(parents == [visited, base, head])
    elif event == 'merge_group':
        group = payload['merge_group']
        ensure(group['base_ref'] == _MAIN)
        base, head = sha(group['base_sha']), sha(group['head_sha'])
        ensure(visited == head and base != head)
        require_object(repo, base)
        result = subprocess.run(
            ['git', 'merge-base', '--is-ancestor', base, visited], cwd=repo,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30, check=False,
        )
        ensure(result.returncode == 0)
    elif event == 'push':
        ensure(payload['ref'] == _MAIN and payload.get('deleted') is not True)
        base, head = sha(payload['before']), sha(payload['after'])
        ensure(visited == head)
    else:
        raise CandidateRejected('candidate_event_unsupported')
    return {
        'event': event, 'testedCommit': visited, 'baseCommit': base, 'headCommit': head,
        'sourceTree': sha(git(repo, 'rev-parse', 'HEAD^{tree}')),
    }


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument('--repo', type=Path, required=True)
    p.add_argument('--tested', required=True)
    p.add_argument('--event', required=True, choices=('pull_request', 'merge_group', 'push'))
    p.add_argument('--event-file', type=Path, required=True)
    args = p.parse_args()
    try:
        with args.event_file.open('rb') as f:
            content = f.read(3*1024*1024+1)
        ensure(len(content) <= 3*1024*1024)
        checked = authorizations(
            repo=args.repo, tested=args.tested, event=args.event, payload=json.loads(content)
        )
    except (ValueError, TypeError, KeyError, OSError, subprocess.SubprocessError):
        print('{"overallStatus":"incomplete","diagnostic":"candidate_identity_invalid"}')
        return 2
    print(json.dumps(checked, sort_keys=True))
    return 0


if __name__ == '__main__':
    sys.exit(main())
