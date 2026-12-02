#!/usr/bin/env python3
"""Verify private complete-gate receipt and print only its safe projection."""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import stat
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

BASE = Path(os.environ.get('BASE2_GATE_REVIEWED_DIR') or (Path(__file__).resolve().parent / 'trusted'))
MANIFEST_BLOB = '760af2640aa2a9d9ab0b16a210a7ae77c1365406'
RUNNER_BLOB = '30cb2b70bd385294fdf73ee39f0ae7bf565c2095'
WRAPPER_BLOB = 'd3061274cf36232328dd71d2c89f3184e985056c'
FULL_SHA = re.compile(r'[a-f0-9]{40}\Z')
DIGEST = re.compile(r'[a-f0-9]{64}\Z')
TIMESTAMP = re.compile(r'20[0-9]{2}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?Z\Z')
VALID_STATES = {'passed', 'failed', 'unavailable', 'not_run'}
ATTEMPT_HEADER = re.compile(rb'=== attempt ([1-3]) (?:exit (-?[0-9]{1,4})|timeout after [0-9]+ seconds) ===(?:\n|$)')


class ReceiptRejected(ValueError):
    pass


def require(condition, code):
    if not condition:
        raise ReceiptRejected(code)


def git(repo, *args):
    return subprocess.check_output(
        ['git', *args], cwd=repo, text=True, timeout=30, stderr=subprocess.DEVNULL
    ).strip()


def git_blob(content: bytes) -> str:
    return hashlib.sha1(f'blob {len(content)}\0'.encode() + content, usedforsecurity=False).hexdigest()


def trusted_runner():
    path = BASE / 'run_complete_gate.py'
    require(
        hashlib.sha256(path.read_bytes()).hexdigest()
        == 'e5fcc5538fcb391e1c9db563ef387d2c9c0e15cdb0b3befd71c7ed9a79c7e62a',
        'trusted_control_changed',
    )
    loader = importlib.util.spec_from_file_location('reviewed_base2_gate', path)
    module = importlib.util.module_from_spec(loader)
    loader.loader.exec_module(module)
    return module


def inventory(repo: Path) -> dict:
    blobs = (
        ('scripts/config/complete-gate-v1.json', 'complete-gate-v1.json', MANIFEST_BLOB),
        ('scripts/python/run_complete_gate.py', 'run_complete_gate.py', RUNNER_BLOB),
        ('scripts/bash/complete-gate.sh', 'complete-gate.sh', WRAPPER_BLOB),
    )
    for candidate, trusted, expected in blobs:
        require(git_blob((BASE / trusted).read_bytes()) == expected, 'trusted_control_changed')
        require(git_blob((repo / candidate).read_bytes()) == expected, 'candidate_control_changed')
    manifest = json.loads((BASE / 'complete-gate-v1.json').read_text())
    trusted_runner().validate_manifest(manifest)
    checks = {item['id']: item for item in manifest['checks'] if item['required'] is True}
    require(len(checks) == len(manifest['checks']) == 132, 'inventory_incomplete')
    return checks


def admission(repo: Path, expected_sha: str) -> tuple[dict, str]:
    require(isinstance(expected_sha, str) and FULL_SHA.fullmatch(expected_sha), 'source_invalid')
    require(git(repo, 'rev-parse', 'HEAD') == expected_sha, 'source_mismatch')
    require(not git(repo, 'status', '--porcelain=v1', '--untracked-files=all'), 'source_dirty')
    tree = git(repo, 'rev-parse', 'HEAD^{tree}')
    require(FULL_SHA.fullmatch(tree), 'tree_invalid')
    return inventory(repo), tree


def time_stamp(value):
    require(isinstance(value, str) and TIMESTAMP.fullmatch(value), 'receipt_time_invalid')
    return datetime.fromisoformat(value)


def verify_passing_transcript(directory_fd: int, item: dict) -> None:
    descriptor = os.open(
        item['artifact'], os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK,
        dir_fd=directory_fd,
    )
    running = hashlib.sha256()
    attempts = []
    size = 0
    start_of_line = True
    with os.fdopen(descriptor, 'rb') as log:
        details = os.fstat(log.fileno())
        require(
            stat.S_ISREG(details.st_mode) and details.st_nlink == 1
            and details.st_uid == os.geteuid() and stat.S_IMODE(details.st_mode) == 0o600,
            'check_artifact_invalid',
        )
        while block := log.readline(65536):
            running.update(block)
            size += len(block)
            marker = ATTEMPT_HEADER.fullmatch(block) if start_of_line else None
            start_of_line = block.endswith(b'\n')
            if marker is not None:
                attempts.append((int(marker[1]), marker[2]))
                require(len(attempts) <= item['attempts'], 'check_transcript_mismatch')
    require(
        size == item['artifactSize'] and running.hexdigest() == item['artifactSha256'],
        'check_artifact_invalid',
    )
    require(
        [number for number, _ in attempts] == list(range(1, item['attempts'] + 1))
        and attempts[-1][1] == b'0', 'check_transcript_mismatch',
    )


# Error hints are one-way projections onto reviewed constants. Even output
# from an untrusted test cannot place its strings into a public PR summary.
ALLOWED_HINTS = {
    'surface-drift-contract': (
        (b'config:stale:shared/config/production-readiness-v1.json', b'', 'reviewed_workflow_policy_digest_drift'),
        (b'"status": "failed"', b'config:stale:', 'tracked_config_digest_drift'),
    ),
    'operations-visual-contract': (
        (b'test_committed_visual_evidence_matches_exact_sources_and_captures', b'VisualEvidenceError', 'reviewed_visual_source_binding'),
        (b'test_all_captures_are_nonempty_pngs_with_bounded_dimensions', b'AssertionError', 'reviewed_capture_geometry'),
    ),
    'media-library-contract': (
        (b'test_media_visual_review.py', b'AssertionError', 'media_review_assertion'),
        (b'test_media_review_renewal.py', b'AssertionError', 'media_review_renewal_assertion'),
    ),
    'digitalocean-tests': (
        (b'ERROR collecting', b'', 'test_collection_failed'),
        (b'Coverage failure:', b'', 'coverage_floor'),
        (b'digitalocean_coverage_partition_failed:', b'', 'test_partition_failed'),
        (b'digitalocean_coverage_failed:exit_', b'', 'coverage_combine_or_report_failed'),
    ),
    'frontend-production-audit': (
        (b'vulnerabilities', b'critical', 'audit_reports_critical'),
        (b'vulnerabilities', b'high', 'audit_reports_high'),
        (b'npm error', b'EAUDIT', 'audit_request_failed'),
        (b'cross-spawn', b'', 'audit_mentions_cross_spawn'),
        (b'react-router', b'', 'audit_mentions_react_router'),
    ),
    'feature-115-email-container-acceptance': (
        *((f'RuntimeError: email_container_check_{state}_{phase}\n'.encode(), b'', f'email_{state}_{phase}')
          for phase in ('first', 'restart', 'second', 'exhausted', 'expired', 'corrupt',
                        'public-key', 'public-budget', 'hardlink-key', 'hardlink-budget')
          for state in ('failed', 'timeout')),
        (b'RuntimeError: email_container_receipt_invalid', b'', 'email_receipt_invalid'),
        (b'email_container_cleanup_failed\n', b'', 'email_cleanup_failed'),
    ),
    'env-tools': (
        (b'coverage for functions does not meet threshold', b'', 'root_function_coverage_below_floor'),
        (b'add-ssh-key.ps1 dry-run does not create files', b'failing tests:', 'root_powershell_test_failure'),
    ),
    'feature-110-reference': (
        (b'test_python_security_repairs_cover_all_deployment_consumers', b'AssertionError:', 'security_reference_assertion'),
    ),
    'production-readiness-contract': (
        (b'workflows inventory drift:', b'AssertionError:', 'workflow_inventory_mismatch'),
        (b'test_repository_baseline_is_an_ancestor', b'AssertionError:', 'planning_baseline_ancestry'),
    ),
    'service-health-contract': (
        (b"ModuleNotFoundError: No module named 'yaml'\n", b'', 'locked_yaml_not_importable'),
    ),
    'visual-contract': (
        (b"ModuleNotFoundError: No module named 'jsonschema'\n", b'', 'locked_jsonschema_not_importable'),
    ),
}


def safe_check_hints(evidence_fd: int, row: dict) -> list[str]:
    signatures = ALLOWED_HINTS.get(row['id'], ())
    size = row['artifactSize']
    if not signatures or size > 262_144:
        return []
    fd = os.open(
        row['artifact'], os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK,
        dir_fd=evidence_fd,
    )
    with os.fdopen(fd, 'rb') as source:
        details = os.fstat(source.fileno())
        require(
            stat.S_ISREG(details.st_mode) and details.st_nlink == 1
            and details.st_uid == os.geteuid() and stat.S_IMODE(details.st_mode) == 0o600,
            'check_artifact_invalid',
        )
        sample = source.read(size + 1)
    require(
        len(sample) == size and hashlib.sha256(sample).hexdigest() == row['artifactSha256'],
        'check_artifact_invalid',
    )
    return sorted(code for first, second, code in signatures if first in sample and second in sample)


def protect_dependency_outcomes(entries: list[dict], inventory: dict, statuses: dict, *, hints=None) -> dict:
    # Derive all names from the reviewed inventory. Never emit process output,
    # exception text, source file names, runner paths, or environment values.
    failed_details = []
    blocked_details = []
    for row in entries:
        name = row['id']
        blockers = sorted(dep for dep in inventory[name]['dependsOn'] if statuses[dep] != 'passed')
        require(bool(blockers) == (statuses[name] == 'not_run'), 'dependency_outcome_invalid')
        if blockers:
            blocked_details.append({'id': name, 'blockedBy': blockers})
        if statuses[name] == 'failed':
            rc = row['exitCode']
            failed_details.append({
                'id': name,
                **({'hints': hints(row)} if hints is not None else {}),
                'attempts': row['attempts'],
                'reason': 'timeout' if rc is None else 'nonzero_exit',
                'exitCode': rc,
                'timeoutSeconds': inventory[name]['timeoutSeconds'],
            })
    return {
        'failedCheckDetails': sorted(failed_details, key=lambda row: row['id']),
        'blockedCheckDetails': sorted(blocked_details, key=lambda row: row['id']),
    }


def project(repo: Path, receipt: Path, *, expected_sha: str, gate_exit: int) -> dict:
    checks, tree = admission(repo, expected_sha)
    require(type(gate_exit) is int and gate_exit in {0, 1, 2}, 'gate_exit_invalid')
    # Only a private result inside the actual runner evidence hierarchy is admissible.
    relative = receipt.absolute().relative_to(repo.absolute())
    require(
        len(relative.parts) == 4
        and relative.parts[:2] == ('.artifacts', 'complete-gate')
        and re.fullmatch(r'20\d{6}T\d{6}Z-\d{1,12}', relative.parts[2])
        and relative.name == 'result.json',
        'receipt_path_invalid',
    )
    require(receipt.stat().st_size < 1024 * 1024, 'receipt_too_large')
    row = trusted_runner().validate_gate_evidence(receipt, repo)
    require(type(row.get('schemaVersion')) is int and row['schemaVersion'] == 1, 'receipt_version_invalid')
    require(row.get('sourceCommit') == expected_sha, 'receipt_source_mismatch')
    require(
        isinstance(row.get('evidenceDigest'), str) and DIGEST.fullmatch(row['evidenceDigest']),
        'receipt_digest_invalid',
    )
    require(time_stamp(row.get('startedAt')) <= time_stamp(row.get('finishedAt')), 'receipt_time_invalid')
    entries = row.get('checks')
    require(isinstance(entries, list) and len(entries) == 132, 'checks_incomplete')
    results = {}
    for item in entries:
        require(isinstance(item, dict), 'check_shape_invalid')
        name, status = item.get('id'), item.get('status')
        require(isinstance(name, str) and name in checks and name not in results, 'check_inventory_invalid')
        require(
            isinstance(status, str) and status in VALID_STATES and item.get('required') is True,
            'check_result_invalid',
        )
        attempts, rc = item.get('attempts'), item.get('exitCode')
        limit = checks[name].get('maxAttempts', 3)
        require(type(attempts) is int and 0 <= attempts <= limit, 'check_attempt_invalid')
        if status in {'passed', 'failed'}:
            require(
                attempts > 0 and item.get('artifact') == f'{name}.log'
                and type(item.get('artifactSize')) is int and item['artifactSize'] > 0
                and isinstance(item.get('artifactSha256'), str)
                and DIGEST.fullmatch(item['artifactSha256']),
                'check_artifact_invalid',
            )
            if status == 'passed':
                require(type(rc) is int and rc == 0, 'check_false_pass')
            else:
                require(rc is None or (type(rc) is int and rc != 0), 'check_false_failure')
        else:
            require(
                attempts == 0 and rc is None and item.get('artifact') is None,
                'check_nonexecution_invalid',
            )
        results[name] = status
    evidence_fd = trusted_runner().open_private_directory(receipt.parent, repo, create=False)
    try:
        for item in entries:
            if item['status'] == 'passed':
                verify_passing_transcript(evidence_fd, item)
        diagnostics = protect_dependency_outcomes(
            entries, checks, results, hints=lambda row: safe_check_hints(evidence_fd, row)
        )
    finally:
        os.close(evidence_fd)
    failed = sum(v == 'failed' for v in results.values())
    not_run = sum(v == 'not_run' for v in results.values())
    unavailable = sum(v == 'unavailable' for v in results.values())
    outcome = 'failed' if failed else 'incomplete' if not_run or unavailable else 'passed'
    require(row.get('overallStatus') == outcome, 'receipt_outcome_invalid')
    require(gate_exit == {'passed': 0, 'failed': 1, 'incomplete': 2}[outcome], 'receipt_exit_mismatch')
    return {
        **diagnostics,
        'schemaVersion': 1,
        'sourceCommit': expected_sha,
        'sourceTree': tree,
        'gateInventoryBlob': MANIFEST_BLOB,
        'evidenceDigest': row['evidenceDigest'],
        'overallStatus': outcome,
        'required': 132,
        'passed': 132 - failed - not_run - unavailable,
        'failed': failed,
        'notRun': not_run,
        'unavailable': unavailable,
        'failedCheckIds': sorted(name for name, state in results.items() if state == 'failed'),
        'notRunCheckIds': sorted(name for name, state in results.items() if state == 'not_run'),
        'unavailableCheckIds': sorted(name for name, state in results.items() if state == 'unavailable'),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--repo', type=Path, required=True)
    parser.add_argument('--expected-sha', required=True)
    parser.add_argument('--receipt', type=Path)
    parser.add_argument('--gate-exit', type=int)
    args = parser.parse_args()
    try:
        if args.receipt is None:
            _, tree = admission(args.repo.resolve(), args.expected_sha)
            print(json.dumps({'sourceCommit': args.expected_sha, 'sourceTree': tree, 'required': 132}))
            return 0
        result = project(
            args.repo.resolve(), args.receipt.absolute(), expected_sha=args.expected_sha, gate_exit=args.gate_exit
        )
        print(json.dumps(result, sort_keys=True))
        return {'passed': 0, 'failed': 1, 'incomplete': 2}[result['overallStatus']]
    except ReceiptRejected as error:
        print(json.dumps({'overallStatus': 'incomplete', 'diagnostic': str(error)}))
        return 2
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        # Never attach feature diagnostics, candidate strings, filesystem paths or
        # exceptions to the public output; these remain in private local evidence.
        print(json.dumps({'overallStatus': 'incomplete', 'diagnostic': 'receipt_unavailable'}))
        return 2


if __name__ == '__main__':
    sys.exit(main())
