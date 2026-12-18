"""Fail closed on unsupported visual workers; route only the work still pending."""
from __future__ import annotations

import argparse
import json
import os
import platform
import re
import subprocess
from pathlib import Path

PROFILES = {
    ('20261129.29.1', '7.0.0-1018-aws'): 'aws',
    ('20261129.29.1', '7.0.0-1020-azure'): 'azure',
}
PROVIDERS = frozenset(PROFILES.values())
EXACT_SHA = re.compile(r'[a-f0-9]{40}')
WORK = re.compile(r'[a-z][a-z0-9-]{0,63}')

def classify(worker):
    if not isinstance(worker, dict):
        return None
    if (worker.get('os'), worker.get('osVersion'), worker.get('architecture')) != (
            'ubuntu', '24.04', 'x86_64'):
        return None
    image, kernel = worker.get('image'), worker.get('kernel')
    if not isinstance(image, str) or not isinstance(kernel, str):
        return None
    return PROFILES.get((image, kernel))

def route(worker, plan, commit, tree):
    provider = classify(worker)
    if provider is None:
        return {'status': 'blocked', 'reason': 'unqualified-runner-profile'}
    if (not EXACT_SHA.fullmatch(commit) or not EXACT_SHA.fullmatch(tree)
            or not isinstance(plan, dict) or set(plan) != {'schemaVersion', 'commit', 'tree', 'pending'}
            or type(plan.get('schemaVersion')) is not int or plan['schemaVersion'] != 1
            or (plan['commit'], plan['tree']) != (commit, tree)):
        return {'status': 'blocked', 'reason': 'wrong-or-incomplete-candidate-plan'}
    pending = plan['pending']
    if (not isinstance(pending, dict) or set(pending) != PROVIDERS
            or any(not isinstance(todo, list) or len(todo) > 32
                   or any(not isinstance(x, str) or not WORK.fullmatch(x) for x in todo)
                   or len(set(todo)) != len(todo) for todo in pending.values())):
        return {'status': 'blocked', 'reason': 'plan-must-enumerate-both-provider-lanes'}
    return {'status': 'ready' if pending[provider] else 'no-work-for-provider',
            'provider': provider, 'tasks': pending[provider],
            'pendingProviders': sorted(p for p, todo in pending.items() if todo)}

def read_plan(p):
    if p.is_symlink() or not p.is_file() or not 0 < p.stat().st_size <= 32768:
        raise ValueError('unsafe-plan')
    def unique(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError('duplicate-plan-key')
            result[key] = value
        return result
    return json.loads(p.read_bytes(), object_pairs_hook=unique)

def main():
    ap = argparse.ArgumentParser(description=__doc__)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument('--release', action='store_true')
    mode.add_argument('--pending-plan', type=Path)
    args = ap.parse_args()
    try:
        osrel = platform.freedesktop_os_release()
        worker = dict(os=osrel.get('ID'), osVersion=osrel.get('VERSION_ID'),
                      architecture=platform.machine(), image=os.environ.get('ImageVersion'),
                      kernel=platform.release())
        if os.environ.get('RUNNER_ENVIRONMENT') != 'github-hosted' or os.environ.get('ImageOS') != 'ubuntu24':
            result = {'status': 'blocked', 'reason': 'unqualified-executor'}
        elif args.release:
            provider = classify(worker)
            result = {'status': 'ready', 'provider': provider} if provider else {
                'status': 'blocked', 'reason': 'unqualified-runner-profile'}
        else:
            commit, tree = subprocess.check_output(
                ['git', 'rev-parse', 'HEAD', 'HEAD^{tree}'], text=True, timeout=5).split()
            result = route(worker, read_plan(args.pending_plan), commit, tree)
    except (OSError, ValueError, subprocess.SubprocessError):
        result = {'status': 'blocked', 'reason': 'runner-plan-unavailable'}
    print(json.dumps(dict(stage='visual-runner-preflight', **result), sort_keys=True), flush=True)
    if result['status'] != 'ready':
        raise SystemExit(2)  # Fail before dependencies; no-work isn't a native success.

if __name__ == '__main__':
    main()
