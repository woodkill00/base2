"""Source contracts for opt-in exact-head hosted complete-gate execution."""
import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
PATH = ROOT / '.github/workflows/ci-complete-gate.yml'


def workflow():
    return yaml.safe_load(PATH.read_text())


def test_admission_is_same_repository_explicit_label_event_only():
    data = workflow()
    events = data.get('on', data.get(True))
    assert events == {'pull_request': {'types': ['labeled']}}
    job = data['jobs']['complete-gate']
    assert job['if'] == (
        "github.event.label.name == 'run-complete-gate' && "
        "github.event.pull_request.head.repo.full_name == github.repository"
    )
    assert data['permissions'] == {'contents': 'read'}
    assert data['concurrency']['cancel-in-progress'] is False
    assert job['timeout-minutes'] == 360
    assert job['runs-on'] == 'ubuntu-24.04'
    assert job['defaults']['run']['shell'] == 'bash'


def test_checkout_is_exact_head_full_history_without_credentials():
    steps = workflow()['jobs']['complete-gate']['steps']
    checkout = steps[0]
    assert checkout['with'] == {
        'ref': '${{ github.event.pull_request.head.sha }}',
        'fetch-depth': 0,
        'persist-credentials': False,
    }
    binding = next(step for step in steps if step.get('id') == 'source')
    assert binding['env']['EXPECTED_SHA'] == '${{ github.event.pull_request.head.sha }}'
    assert 'git rev-parse HEAD' in binding['run']
    assert 'git status --porcelain=v1 --untracked-files=all' in binding['run']


def test_prerequisites_and_repetitions_precede_unchanged_supported_gate():
    steps = workflow()['jobs']['complete-gate']['steps']
    ids = [step.get('id') for step in steps]
    required = ['source', 'python', 'node', 'dependencies', 'browsers', 'fonts', 'images', 'clean', 'repetitions', 'gate', 'evidence']
    assert [item for item in ids if item in required] == required
    by_id = {step['id']: step for step in steps if 'id' in step}
    deps = by_id['dependencies']['run']
    for name in ['requirements-dev-api.txt', 'requirements-dev-django.txt', 'digital_ocean/requirements.txt']:
        assert name in deps
    assert '-r requirements-dev.txt' not in deps  # conflicting pytest-cov pins
    assert deps.count('-m pip check') == 3
    assert 'npm ci --prefix react-app --legacy-peer-deps' in deps
    assert 'npm ci --prefix e2e' in deps
    assert 'chromium firefox webkit' in by_id['browsers']['run']
    assert 'npm --prefix e2e run install:browsers' in by_id['browsers']['run']
    assert 'fonts-ubuntu=0.869+git20240321-0ubuntu1' in by_id['fonts']['run']
    images = by_id['images']['run']
    for service in ['api', 'django']:
        assert f'--tag base2-local-{service}:latest {service}' in images
    assert by_id['repetitions']['run'] == '.venv/bin/python digital_ocean/scripts/python/feature_106_repetitions.py'
    assert by_id['gate']['run'] == 'bash scripts/bash/complete-gate.sh'
    assert by_id['gate']['env'] == {
        'BASE2_COVERAGE_BASE_SHA': '${{ github.event.pull_request.base.sha }}',
        'BASE2_WORKSPACE_COVERAGE_RUN': '${{ github.run_id }}-${{ github.run_attempt }}',
    }
    assert 'if' not in by_id['gate']
    redis_mirror = workflow()['jobs']['complete-gate']['steps']
    redis_mirror = next(step['run'] for step in redis_mirror if step.get('id') == 'images')
    backend = yaml.safe_load((ROOT / '.github/workflows/ci-backend.yml').read_text())
    pinned = backend['jobs']['backend-integration']['services']['redis']['image']
    assert f"redis_image='{pinned}'" in redis_mirror
    assert 'docker pull "$redis_image"' in redis_mirror
    assert 'docker tag "$redis_image" redis:7.2-alpine' in redis_mirror
    assert 'git status --porcelain=v1 --untracked-files=all' in by_id['clean']['run']


def test_evidence_is_narrow_failure_preserving_and_no_privileged_inputs():
    data = workflow()
    steps = data['jobs']['complete-gate']['steps']
    text = PATH.read_text()
    for forbidden in ['pull_request_target', 'secrets.', 'continue-on-error', '|| true', '--update-snapshots', 'workflow_dispatch', 'docker system prune']:
        assert forbidden not in text
    for step in steps:
        if 'uses' in step:
            assert len(step['uses'].rsplit('@', 1)[1]) == 40
    evidence = next(step for step in steps if step.get('id') == 'evidence')
    assert evidence['if'] == 'always()'
    assert evidence['with']['if-no-files-found'] == 'error' 
    assert evidence['with']['retention-days'] == 7
    paths = evidence['with']['path'].splitlines()
    assert paths == [
        '${{ runner.temp }}/complete-gate-evidence/stages.md',
        '${{ runner.temp }}/complete-gate-evidence/gate-summary.json',
    ]



def test_supplemental_dependencies_honor_existing_pins_and_import_preflight():
    steps = workflow()['jobs']['complete-gate']['steps']
    deps = next(step['run'] for step in steps if step.get('id') == 'dependencies')
    for pin, source in [
        ('jsonschema==4.25.1', 'digital_ocean/requirements.txt'),
        ('cryptography==50.0.1', 'api/requirements.txt'),
        ('psycopg2-binary==2.9.12', 'api/requirements.txt'),
    ]:
        assert pin in (ROOT / source).read_text().splitlines()
        assert pin in deps
    assert '"$GITHUB_WORKSPACE/.venv-api/bin" >> "$GITHUB_PATH"' in deps
    for prefix, modules in [
        ('.venv/bin/python', ['azure.core.exceptions', 'cryptography', 'jsonschema', 'psycopg2', 'pydo']),
        ('.venv-api/bin/python', ['celery', 'fastapi', 'pypdf', 'pydantic_settings', 'redis', 'jsonschema']),
        ('.venv-django/bin/python', ['django', 'pytest_django', 'mypy', 'ruff']),
    ]:
        preflight = next(line for line in deps.splitlines() if line.startswith(prefix + " -c 'import "))
        assert all(module in preflight for module in modules)
    assert 'test "$(node --version)" = v24.20.0' in deps
    assert 'test "$(npm --version)" = 11.19.0' in deps


def test_setup_failure_summary_reports_only_fixed_step_outcomes():
    summary = next(step for step in workflow()['jobs']['complete-gate']['steps'] if step['name'].startswith('Summarize'))
    assert summary['if'] == 'always()'
    assert all(value.startswith('${{ steps.') and value.endswith('.outcome }}') for value in summary['env'].values())
    assert 'Setup failure or skipped gate is not a complete-gate pass.' in summary['run']
    assert 'env' not in summary['run']
    assert 'printenv' not in PATH.read_text()


def test_packaging_projects_only_public_fields_before_upload():
    steps = workflow()['jobs']['complete-gate']['steps']
    package = next(step for step in steps if step.get('id') == 'package')
    assert package['if'] == "always() && steps.source.outcome == 'success'"
    assert 'git rev-parse HEAD' in package['run']
    assert 'python3 -m scripts.python.complete_gate_public_evidence' in package['run']
    assert package['env']['BASE_SHA'] == '${{ github.event.pull_request.base.sha }}'
    assert not any(name in PATH.read_text() for name in ['receipts.tar', 'failure.log', '/*.log'])


HEAD_SHA = 'a' * 40
MARKER = 'unknown synthetic stderr: do not publish'


def fixture(check_id, command=None, *, depends=(), tools=(), timeout=10):
    return {
        'id': check_id,
        'command': command or [sys.executable, '-c', 'pass'],
        'required': True,
        'timeoutSeconds': timeout,
        'dependsOn': list(depends),
        'requiredTools': list(tools),
    }


def write_manifest(root, checks):
    path = root / 'scripts/config/complete-gate-v1.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    manifest = {'schemaVersion': 1, 'checks': checks}
    path.write_text(json.dumps(manifest))
    return path, manifest


def run_report(root, *, outcome='skipped', repetitions='skipped'):
    # Exercise the real module entry point in a hermetic child.
    out = root / 'runner-temp' / 'complete-gate-evidence'
    out.mkdir(parents=True, exist_ok=True)
    command = [sys.executable, '-m', 'scripts.python.complete_gate_public_evidence']
    return subprocess.run(
        command, cwd=root,
        env={
            'HOME': str(root), 'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8',
            'PYTHONPATH': str(ROOT), 'PYTHONDONTWRITEBYTECODE': '1',
            'EXPECTED_SHA': HEAD_SHA, 'BASE_SHA': 'b' * 40, 'SOURCE_TREE': 'c' * 40,
            'GITHUB_RUN_ID': '1234', 'GITHUB_RUN_ATTEMPT': '2',
            'GATE_OUTCOME': outcome, 'REPETITIONS_OUTCOME': repetitions,
            'RUNNER_TEMP': str(out.parent), 'GITHUB_STEP_SUMMARY': str(root / 'job-summary.md'),
        },
        text=True, capture_output=True, timeout=10, check=False,
    ), out / 'gate-summary.json'


def test_success_without_receipt_fails_closed(tmp_path):
    write_manifest(tmp_path, [fixture('test-gate')])
    result, output = run_report(tmp_path, outcome='success')
    assert result.returncode != 0
    assert result.stderr.strip() == 'successful_gate_missing_receipt'
    assert not output.exists()


@pytest.mark.parametrize(('outcome', 'reason'), [
    ('skipped', 'gate-not-started'), ('failure', 'gate-receipt-missing'),
    ('cancelled', 'gate-receipt-missing'),
])
def test_no_receipt_never_passes_and_reports_which_check_lacks_evidence(tmp_path, outcome, reason):
    write_manifest(tmp_path, [fixture('test-gate')])
    result, output = run_report(tmp_path, outcome=outcome)
    assert result.returncode == 0, result.stderr
    report = json.loads(output.read_text())
    assert report['overallStatus'] == 'incomplete'
    assert report['reason'] == reason
    assert report['checks'][0]['id'] == 'test-gate'
    row = report['checks'][0]
    assert row['status'] == ('not_run' if outcome == 'skipped' else 'unobserved')
    assert row['attempts'] is None and row['exitCode'] is None
    assert 'startedAt' not in row and 'finishedAt' not in row
    summary = (tmp_path / 'job-summary.md').read_text()
    assert ('Not run' if outcome == 'skipped' else 'Evidence missing') in summary
    assert 'Required checks passed: **0/1**' in summary


def test_projection_rejects_symlink_without_reading_target(tmp_path):
    write_manifest(tmp_path, [fixture('test-gate')])
    target = tmp_path / 'do-not-read'
    target.write_text(MARKER)
    root = tmp_path / '.artifacts/complete-gate/run'
    root.mkdir(parents=True, mode=0o700)
    (root / 'result.json').symlink_to(target)
    result, output = run_report(tmp_path)
    assert result.returncode != 0
    assert result.stderr.strip() == 'complete_gate_private_evidence_validation_failed'
    assert not output.exists()
    assert target.read_text() == MARKER


def test_failed_runner_public_receipt_keeps_checks_times_exit_and_not_raw_output(tmp_path):
    from scripts.python.run_complete_gate import run_gate

    path, manifest = write_manifest(tmp_path, [
        fixture('intentional-failure', [sys.executable, '-c',
            f'import sys; print({MARKER!r}, file=sys.stderr); raise SystemExit(17)']),
        fixture('dependency-blocked', depends=['intentional-failure']),
        fixture('tool-unavailable', tools=['base2-absent-synthetic-tool']),
        fixture('intentional-timeout', [sys.executable, '-c', 'import time; time.sleep(4)'], timeout=1),
        fixture('successful-check'),
    ])
    private = tmp_path / '.artifacts/complete-gate/unit-fixture'
    result = run_gate(manifest, tmp_path, private, source_commit=HEAD_SHA)
    assert result['overallStatus'] == 'failed'
    assert MARKER in (private / 'intentional-failure.log').read_text()
    assert (private / 'intentional-failure.log').stat().st_mode & 0o777 == 0o600
    # Repetition failures can also contain arbitrary stderr; the public projection never walks them.
    rep = tmp_path / '.artifacts/feature-106-repetitions/failures/test/run'
    rep.mkdir(parents=True)
    (rep / 'failure.log').write_text(MARKER)
    child, output = run_report(tmp_path, outcome='failure')
    assert child.returncode == 0, child.stderr
    summary = (tmp_path / 'job-summary.md').read_text()
    assert MARKER not in output.read_text() + child.stdout + child.stderr + summary
    assert '| `intentional-failure` | Failed | nonzero-exit | 17 | 1 |' in summary
    assert '| `dependency-blocked` | Not run | dependency-did-not-pass | - | 0 | - | `intentional-failure` |' in summary
    assert '| `intentional-timeout` | Failed | timeout | - | 1 |' in summary
    assert [entry.name for entry in output.parent.iterdir()] == ['gate-summary.json']
    report = json.loads(output.read_text())
    assert report['headCommit'] == HEAD_SHA
    assert report['baseCommit'] == 'b' * 40
    assert report['sourceTree'] == 'c' * 40
    assert report['manifestSha256'] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert report['githubRunAttempt'] == 2
    assert report['requiredChecks'] == 5
    rows = {row['id']: row for row in report['checks']}
    assert rows['intentional-failure']['exitCode'] == 17
    assert rows['intentional-failure']['reason'] == 'nonzero-exit'
    assert rows['dependency-blocked']['blockedBy'] == ['intentional-failure']
    assert rows['tool-unavailable']['reason'] == 'required-tool-unavailable'
    assert rows['intentional-timeout']['reason'] == 'timeout'
    assert rows['intentional-timeout']['exitCode'] is None
    assert rows['successful-check']['status'] == 'passed'
    for row in rows.values():
        assert {'startedAt', 'finishedAt', 'attempts'} <= row.keys()
        assert {'artifact', 'diagnostic', 'command'}.isdisjoint(row)


@pytest.mark.parametrize(('modified', 'error'), [
    ('stale', 'gate_source_mismatch'), ('inventory', 'gate_inventory_mismatch'),
    ('command', 'gate_manifest_digest_mismatch'), ('stage', 'gate_outcome_mismatch'),
    ('repetitions', 'successful_gate_missing_repetitions'),
])
def test_receipt_mismatch_cannot_report_pass(tmp_path, modified, error):
    from scripts.python.run_complete_gate import run_gate

    _, manifest = write_manifest(tmp_path, [fixture('passing-check')])
    run_gate(manifest, tmp_path, tmp_path / '.artifacts/complete-gate/run',
             source_commit='0' * 40 if modified == 'stale' else HEAD_SHA)
    if modified == 'inventory':
        write_manifest(tmp_path, [fixture('different-check-same-count')])
    if modified == 'command':
        write_manifest(tmp_path, [fixture('passing-check', [sys.executable, '-c', 'print(1)'])])
    child, output = run_report(tmp_path, outcome='failure' if modified == 'stage' else 'success')
    assert child.returncode != 0 and child.stderr.strip() == error
    assert not output.exists()


def test_exact_manifest_success_binds_every_required_id_without_publishing_repetition_files(tmp_path):
    from digital_ocean.scripts.python import feature_106_repetitions as rep
    from scripts.python.run_complete_gate import manifest_definition_sha256

    def with_digest(payload):
        canonical = json.dumps(payload, sort_keys=True, separators=(',', ':')).encode()
        return {**payload, 'evidenceDigest': hashlib.sha256(canonical).hexdigest()}

    manifest_file = tmp_path / 'scripts/config/complete-gate-v1.json'
    manifest_file.parent.mkdir(parents=True)
    raw = (ROOT / manifest_file.relative_to(tmp_path)).read_bytes()
    manifest_file.write_bytes(raw)
    inventory = json.loads(raw)['checks']
    allowed = {item['id'] for item in inventory if item['required']}
    instant = '2026-12-03T13:00:00Z'
    private = tmp_path / '.artifacts'
    private.mkdir(mode=0o700)
    results = private / 'complete-gate' / 'synthetic-fixture'
    results.parent.mkdir(mode=0o700)
    results.mkdir(mode=0o700)
    content_hash = hashlib.sha256(MARKER.encode()).hexdigest()
    rows = []
    for item in inventory:
        log = results / (item['id'] + '.log')
        log.write_text(MARKER)
        log.chmod(0o600)
        rows.append({
            'id': item['id'], 'required': item['required'], 'status': 'passed',
            'startedAt': instant, 'finishedAt': instant, 'exitCode': 0, 'attempts': 1,
            'artifact': log.name, 'artifactSize': len(MARKER), 'artifactSha256': content_hash,
            'diagnostic': MARKER,
        })
    receipt = results / 'result.json'
    receipt.write_text(json.dumps(with_digest({
        'schemaVersion': 1, 'sourceCommit': HEAD_SHA, 'overallStatus': 'passed',
        'manifestDefinitionSha256': manifest_definition_sha256(json.loads(raw)),
        'startedAt': instant, 'finishedAt': instant, 'checks': rows,
    })))
    receipt.chmod(0o600)
    repeats = private / 'feature-106-repetitions' / HEAD_SHA
    repeats.mkdir(parents=True, mode=0o700)
    files = []
    for suite in rep.SUITES:
        for iteration in range(1, rep.REPETITIONS + 1):
            log = repeats / f'{suite}-{iteration}.log'
            log.write_text(MARKER)
            log.chmod(0o600)
            files.append({'name': log.name, 'sha256': content_hash, 'bytes': len(MARKER)})
    receipt = repeats / 'result.json'
    receipt.write_text(json.dumps(with_digest({
        'schemaVersion': 1, 'sourceCommit': HEAD_SHA, 'status': 'passed',
        'repetitionsPerSuite': rep.REPETITIONS,
        'suiteCommands': {name: list(command) for name, command in rep.SUITES.items()},
        'files': files, 'nativeCrashRecoveries': [],
    })))
    receipt.chmod(0o600)
    child, output = run_report(tmp_path, outcome='success', repetitions='success')
    assert child.returncode == 0, child.stderr
    report = json.loads(output.read_text())
    assert report['overallStatus'] == 'passed'
    assert report['manifestSha256'] == hashlib.sha256(raw).hexdigest()
    assert report['requiredChecks'] == len(allowed)
    assert {row['id'] for row in report['checks'] if row['required']} == allowed
    assert MARKER not in output.read_text()
    assert 'suiteCommands' not in output.read_text()


def test_root_install_matches_existing_locked_security_peer_policy():
    security = yaml.safe_load((ROOT / '.github/workflows/security.yml').read_text())
    root_audit = next(step['run'] for step in security['jobs']['npm-audit']['steps']
                      if step.get('name') == 'Install root deps')
    root_licenses = next(step['run'].splitlines()[0] for step in security['jobs']['node-licenses']['steps']
                         if step.get('name') == 'Install locked Node dependencies')
    dependencies = next(step['run'] for step in workflow()['jobs']['complete-gate']['steps']
                        if step.get('id') == 'dependencies')
    root_install = [line for line in dependencies.splitlines()
                    if line.startswith('npm ci') and '--prefix' not in line]
    assert root_install == [root_audit] == [root_licenses] == ['npm ci --legacy-peer-deps']


def fresh_source_repository(root):
    environment = {'PATH': '/usr/bin:/bin', 'HOME': str(root),
                   'GIT_CONFIG_NOSYSTEM': '1', 'GIT_CONFIG_GLOBAL': '/dev/null'}

    def git(*args):
        return subprocess.run(['git', *args], cwd=root, env=environment,
                              text=True, capture_output=True, timeout=10, check=True).stdout.strip()

    git('init', '-q')
    (root / '.gitignore').write_text((ROOT / '.gitignore').read_text())
    (root / 'source.txt').write_text('original source\n')
    git('add', '.gitignore', 'source.txt')
    git('-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
        '-c', 'commit.gpgsign=false', '-c', 'core.hooksPath=/dev/null',
        'commit', '-qm', 'isolated source fixture')
    return git, environment


def run_source_guard(root, sha, environment):
    clean = next(step['run'] for step in workflow()['jobs']['complete-gate']['steps']
                 if step.get('id') == 'clean')
    guard = clean.split('.venv-api/bin/python -m pytest', 1)[0]
    return subprocess.run(['bash', '-e', '-o', 'pipefail', '-c', guard], cwd=root,
                          env={**environment, 'EXPECTED_SHA': sha}, text=True,
                          capture_output=True, timeout=10, check=False)


def test_fresh_checkout_generated_environments_do_not_dirty_source(tmp_path):
    git, environment = fresh_source_repository(tmp_path)
    sha = git('rev-parse', 'HEAD')
    for name in ['.venv', '.venv-api', '.venv-django']:
        (tmp_path / name).mkdir()
        (tmp_path / name / 'pyvenv.cfg').write_text('synthetic generated environment\n')
    assert git('status', '--porcelain=v1', '--untracked-files=all') == ''
    assert run_source_guard(tmp_path, sha, environment).returncode == 0


@pytest.mark.parametrize('change', ['tracked', 'untracked', 'nested-environment'])
def test_generated_ignores_do_not_hide_other_source_changes(tmp_path, change):
    git, environment = fresh_source_repository(tmp_path)
    sha = git('rev-parse', 'HEAD')
    paths = {'tracked': 'source.txt', 'untracked': 'other.txt',
             'nested-environment': 'nested/.venv-api/source.py'}
    path = tmp_path / paths[change]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('changed source\n')
    result = run_source_guard(tmp_path, sha, environment)
    assert result.returncode != 0
    assert 'dirty-source:' in result.stdout
    assert paths[change] in result.stdout


def test_dirty_source_diagnostics_are_quoted_bounded_paths_only(tmp_path):
    git, environment = fresh_source_repository(tmp_path)
    sha = git('rev-parse', 'HEAD')
    for number in range(30):
        name = f'{number:02d}-::warning::\n' + 'x' * 180
        (tmp_path / name).write_text('NEVER_EMIT_FILE_CONTENTS')
    result = run_source_guard(tmp_path, sha, environment)
    assert result.returncode != 0
    lines = result.stdout.splitlines()
    assert lines[0] == 'dirty-source-count: 30'
    assert len(lines) == 21
    assert all(line.startswith("dirty-source: '") for line in lines[1:])
    assert all(len(line) <= 1000 for line in lines)
    assert 'NEVER_EMIT_FILE_CONTENTS' not in result.stdout


def test_generated_ignore_does_not_hide_changes_to_already_tracked_file(tmp_path):
    git, environment = fresh_source_repository(tmp_path)
    path = tmp_path / '.venv-api/tracked.txt'
    path.parent.mkdir()
    path.write_text('tracked original')
    git('add', '-f', '.venv-api/tracked.txt')
    git('-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
        '-c', 'commit.gpgsign=false', '-c', 'core.hooksPath=/dev/null',
        'commit', '-qm', 'tracked-file negative fixture')
    sha = git('rev-parse', 'HEAD')
    path.write_text('changed tracked source')
    result = run_source_guard(tmp_path, sha, environment)
    assert result.returncode != 0
    assert '.venv-api/tracked.txt' in result.stdout


def test_clean_guard_still_rejects_different_source_sha(tmp_path):
    _, environment = fresh_source_repository(tmp_path)
    result = run_source_guard(tmp_path, '0' * 40, environment)
    assert result.returncode != 0


def test_critical_diagnostic_registry_uses_current_observer_step_and_upload_names():
    registry = json.loads((ROOT / 'scripts/config/ci-evidence.json').read_text())
    paths = (
        'ci-complete-gate.yml', 'ci-visual-review.yml', 'api-image-reuse-shadow.yml',
        'frontend-build-reuse-shadow.yml', 'release-process-contract.yml',
    )
    for name in paths:
        relative = '.github/workflows/' + name
        workflow_data = yaml.safe_load((ROOT / relative).read_text())
        rule = registry[relative]
        assert rule['name'] == workflow_data['name']
        named = {step['name']: step for job in workflow_data['jobs'].values()
                 for step in job.get('steps', []) if 'name' in step}
        assert set(rule['steps']) <= named.keys()
        for upload in rule['uploads'].keys() | rule.get('uploadPatterns', {}).keys():
            assert named[upload]['uses'].split('@')[0] == 'actions/upload-artifact'
    gate = registry['.github/workflows/ci-complete-gate.yml']
    assert 'Project validated private receipts onto public fields' in gate['steps']
    assert 'Retain public verdict and safe stage summary' in gate['uploadPatterns']


def test_exec_failure_preserves_previous_and_unrelated_checks(tmp_path):
    from scripts.python.run_complete_gate import run_gate

    invalid = tmp_path / "invalid-private-executable"
    invalid.write_text("invalid executable; subprocess cannot start")
    invalid.chmod(0o700)
    _, manifest = write_manifest(tmp_path, [
        fixture("first-success"),
        fixture("launch-failure", [str(invalid)], tools=[str(invalid)], depends=["first-success"]),
        fixture("dependent", depends=["launch-failure"]),
        fixture("later-independent", depends=["first-success"]),
    ])
    private = tmp_path / ".artifacts/complete-gate/launch-failure"
    result = run_gate(manifest, tmp_path, private, source_commit=HEAD_SHA)
    assert result["overallStatus"] == "failed"
    assert (private / "launch-failure.log").read_text().strip() == "=== attempt 1 process launch failed ==="
    child, output = run_report(tmp_path, outcome="failure")
    assert child.returncode == 0, child.stderr
    report = json.loads(output.read_text())
    rows = {row["id"]: row for row in report["checks"]}
    assert rows["first-success"]["status"] == rows["later-independent"]["status"] == "passed"
    assert rows["dependent"]["blockedBy"] == ["launch-failure"]
    failed = rows["launch-failure"]
    assert (failed["status"], failed["reason"], failed["exitCode"], failed["attempts"]) == (
        "failed", "process-launch-failed", None, 1,
    )
    assert str(tmp_path) not in output.read_text()
    assert invalid.name not in (tmp_path / "job-summary.md").read_text()


def test_allowlisted_first_failure_evidence_never_projects_output(tmp_path):
    from scripts.python.run_complete_gate import run_gate

    marker = ("FAIL: test_repository_baseline_is_an_ancestor (scripts.tests."
              "test_production_readiness_contract.ProductionReadinessContractTests.test_repository_baseline_is_an_ancestor)")
    _, manifest = write_manifest(tmp_path, [
        fixture("production-readiness-contract", [
            sys.executable, "-c", f"import sys; print({marker!r}); print({MARKER!r}); sys.exit(1)",
        ]),
        fixture("other-failure", [
            sys.executable, "-c", f"import sys; print({MARKER!r}); sys.exit(42)",
        ]),
    ])
    run_gate(manifest, tmp_path, tmp_path / ".artifacts/complete-gate/allowlist",
             source_commit=HEAD_SHA)
    child, output = run_report(tmp_path, outcome="failure")
    assert child.returncode == 0, child.stderr
    data = output.read_text()
    summary = (tmp_path / "job-summary.md").read_text()
    assert marker not in data + summary
    assert MARKER not in data + summary
    rows = {row["id"]: row for row in json.loads(data)["checks"]}
    assert rows["production-readiness-contract"]["reason"] == "nonzero-exit"
    assert rows["production-readiness-contract"]["firstFailureCause"] == "planning-baseline-ancestry-failed"
    assert "planning-baseline-ancestry-failed" in summary
    assert "firstFailureCause" not in rows["other-failure"]


def test_successful_retry_keeps_first_failure_reason_and_redacts_log(tmp_path):
    from scripts.python.run_complete_gate import run_gate

    marker = ("FAIL: test_repository_baseline_is_an_ancestor (scripts.tests."
              "test_production_readiness_contract.ProductionReadinessContractTests.test_repository_baseline_is_an_ancestor)")
    command = [
        sys.executable, "-c",
        "from pathlib import Path; import sys; attempt = Path('attempt-marker'); "
        "retried = attempt.exists(); attempt.touch(); "
        f"print('ok' if retried else {('segmentation fault' + chr(10) + marker + chr(10) + MARKER)!r}); "
        "sys.exit(0 if retried else 1)",
    ]
    first = fixture("production-readiness-contract", command)
    last = fixture("unrelated-fails", [sys.executable, "-c", "raise SystemExit(2)"])
    _, manifest = write_manifest(tmp_path, [first, last])
    private = tmp_path / ".artifacts/complete-gate/first-failure-retry"
    result = run_gate(manifest, tmp_path, private, source_commit=HEAD_SHA)
    assert result["overallStatus"] == "failed"
    raw_log = (private / "production-readiness-contract.log").read_text()
    assert "=== attempt 1 exit 1 ===" in raw_log
    assert "=== attempt 2 exit 0 ===" in raw_log
    child, output = run_report(tmp_path, outcome="failure")
    assert child.returncode == 0, child.stderr
    report = json.loads(output.read_text())
    rows = {row["id"]: row for row in report["checks"]}
    recovered = rows["production-readiness-contract"]
    assert (recovered["status"], recovered["reason"], recovered["attempts"]) == (
        "passed", "recovered-after-retry", 2,
    )
    assert recovered["firstFailureReason"] == "nonzero-exit"
    assert recovered["firstFailureCause"] == "planning-baseline-ancestry-failed"
    summary = (tmp_path / "job-summary.md").read_text()
    assert "Recovered" in summary
    assert "planning-baseline-ancestry-failed" in summary
    assert marker not in output.read_text() + summary
    assert MARKER not in output.read_text() + summary
