"""Require one shared preflight before provider-sensitive workflow setup."""
import argparse
from pathlib import Path
import re

import yaml

ROUTE = '.github/tools/visual_runner_route.py'
MODE = re.compile(r'python3 [.]github/tools/visual_runner_route[.]py (?:--release|--pending-plan [.]github/[a-z0-9_./-]+[.]json)')
SENSITIVE = re.compile(
    r'/var/lib/base2-(?:release|adjacent)-tools|provision-media-native@|'
    r'\b(?:media-native-launcher|adjacent-native-launcher|required-adjacent-[a-z-]+-launcher)\b|'
    r'BASE2_(?:MEDIA_NATIVE_RUNNER_REQUIRED|ADJACENT_NATIVE_RUNNER_REQUIRED)|'
    r'\b7[.]0[.]0-10[0-9]+-(?:aws|azure)\b|'
    r'test:(?:media|workspace|operations)-release|'
    r'playwright[.](?:media-release|workspace-release|volcano|journeys|operations-release)[.]config'
)
SETUP = re.compile(r"actions/setup-|\bnpm\s+(?:ci|install|run build)|\b(?:apt-get|pip)\s+install|\bplaywright\s+install|\bcurl\s")
PREFIX = "steps.visual-runner-preflight.outcome == 'success' && ("
MANDATORY = {
    'release-process-contract.yml': {'required-complete-execution'},
    'ci-complete-gate.yml': {'complete-gate', 'workspace-gate-probe'},
    'ci-frontend.yml': {'frontend'},
    'ci-visual-review.yml': {'visual-review'},
}

class WorkflowLoader(yaml.SafeLoader):
    pass

def mapping(loader, node, deep=False):
    loader.flatten_mapping(node)
    result = {}
    for k, v in node.value:
        key = loader.construct_object(k, deep=deep)
        if key in result:
            raise ValueError('duplicate YAML key')
        result[key] = loader.construct_object(v, deep=deep)
    return result

WorkflowLoader.add_constructor('tag:yaml.org,2002:map', mapping)

def audit(name, document):
    if not isinstance(document, dict) or not isinstance(document.get('jobs'), dict):
        return ['missing-workflow-jobs']
    jobs = document['jobs']
    errors = [f'{j}: declared visual job missing' for j in sorted(MANDATORY.get(name, set()) - jobs.keys())]
    for job_id, job in jobs.items():
        if not isinstance(job, dict):
            errors.append(f'{job_id}: invalid job')
            continue
        steps = job.get('steps', [])
        if not isinstance(steps, list) or any(not isinstance(s, dict) for s in steps):
            errors.append(f'{job_id}: invalid steps')
            continue
        if not (
            job_id in MANDATORY.get(name, ())
            or SENSITIVE.search(str(document.get('env', {})) + str(job))
            or any(ROUTE in str(step.get('run', '')) for step in steps)
        ):
            continue
        problems = []
        def env_keys(value):
            return set(value) if isinstance(value, dict) else (
                set() if value is None else {'invalid-environment'})
        untrusted_runner_inputs = {'ImageVersion', 'ImageOS', 'RUNNER_ENVIRONMENT',
                                   'PATH', 'PYTHONPATH', 'PYTHONHOME', 'BASH_ENV',
                                   'invalid-environment'}
        if untrusted_runner_inputs & (env_keys(document.get('env')) | env_keys(job.get('env'))):
            problems.append('visual jobs must not override runner identity or the preflight interpreter')
        if job.get('runs-on') != 'ubuntu-24.04' or 'continue-on-error' in job:
            problems.append('visual jobs require explicit Ubuntu 24.04 and a blocking result')
        idx = [i for i, s in enumerate(steps) if s.get('id') == 'visual-runner-preflight']
        if len(idx) != 1:
            problems.append('exactly one shared visual-runner-preflight step is required')
        else:
            n = idx[0]
            preflight = steps[n]
            if not MODE.fullmatch(str(preflight.get('run', '')).strip()) or any(
                    x in preflight for x in ('if', 'continue-on-error', 'uses', 'env')) or preflight.get(
                            'working-directory', job.get('defaults', {}).get('run', {}).get('working-directory', '.')) != '.':
                problems.append('preflight must unconditionally invoke the shared router')
            checkout = [i for i, s in enumerate(steps[:n])
                        if str(s.get('uses', '')).startswith('actions/checkout@')]
            shell = preflight.get('shell', job.get('defaults', {}).get('run', {}).get('shell', 'bash'))
            if shell != 'bash':
                problems.append('preflight must use the stock Bash shell')
            if len(checkout) != 1:
                problems.append('checkout must precede the shared router')
            # Only checkout and optional harmless immutable-source check can precede it.
            for i, s in enumerate(steps[:n]):
                if i in checkout:
                    if 'if' in s or 'continue-on-error' in s:
                        problems.append('checkout must not be conditional or non-blocking')
                    continue
                if (s.get('id') != 'source' or s.get('run', '').strip() !=
                        'test "$(git rev-parse HEAD)" = "$EXPECTED_SHA"\n'
                        'test -z "$(git status --porcelain=v1 --untracked-files=all)"'
                        or any(x in s for x in ('if', 'continue-on-error', 'uses', 'working-directory'))):
                    problems.append('setup or work appears before the shared router')
            for s in steps[n+1:]:
                cond = str(s.get('if', ''))
                code = str(s.get('run', '')) + str(s.get('uses', ''))
                cond = cond.strip().removeprefix('${{').removesuffix('}}').strip()
                if ('always()' in cond or 'failure()' in cond) and (SENSITIVE.search(code) or SETUP.search(code)):
                    if not cond.startswith(PREFIX) or not cond.endswith(')'):
                        problems.append('provider-sensitive work must not bypass preflight failure')
                    else:
                        # Require the guard as a top-level conjunct; reject an appended OR.
                        clause = cond[len(PREFIX):-1]
                        depth = 0
                        for char in clause:
                            depth += (char == '(') - (char == ')')
                            if depth < 0:
                                break
                        if depth != 0:
                            problems.append('provider-sensitive work must not bypass preflight failure')
        errors.extend(f'{job_id}: {reason}' for reason in dict.fromkeys(problems))
    return errors

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--directory', type=Path, default=Path('.github/workflows'))
    args = p.parse_args()
    files = sorted({*args.directory.glob('*.yml'), *args.directory.glob('*.yaml')})
    by_name = {f.name for f in files}
    errors = [f'{name}: required workflow missing' for name in sorted(MANDATORY.keys() - by_name)]
    for f in files:
        try:
            if not f.is_file() or f.is_symlink() or f.stat().st_size > 512 * 1024:
                raise ValueError('unsafe-workflow-file')
            problems = audit(f.name, yaml.load(f.read_text(encoding='utf-8'), Loader=WorkflowLoader))
        except (ValueError, OSError, yaml.YAMLError):
            problems = ['workflow cannot be parsed safely']
        errors.extend(f'{f.name}: {reason}' for reason in problems)
    for err in errors:
        print('::error::Visual workflow policy: ' + err)
    if errors:
        raise SystemExit(2)
    print(f'Visual runner policy verified across {len(files)} workflows.')

if __name__ == '__main__':
    main()
