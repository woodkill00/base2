"""Bounded synthetic shell PNG copies; original results and artifacts stay authoritative."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

from scripts.python import (
    confirmation_evidence,
    continuous_evidence,
    sequence_evidence,
    visual_matrix_artifacts,
    workspace_checkpoints,
    workspace_ownership,
)

BUDGET = 28 * 1024 * 1024
SLOTS = 480
MAX_FILES = 65536
MAX_METADATA = 512 * 1024
TOTAL_BYTES = 6 * 1024 * 1024 * 1024
MAX_PATH_BYTES = 300
SUITES = ('layout', 'volcano', 'settings', 'workspace', 'journeys', 'media_hc', 'operations_hc')
LAYOUT_CASES = ('appearance-preferences', 'interaction-contract', 'representative',
                'route-families', 'settings-interruption', 'workspace-policy-settings',
                'workspace-review', 'volcano-preservation', 'accessible-layout',
                'google-security-policy', 'home-controls', 'negative-controls')
COMMON = r'(?:current-scrollport-(?:top|middle|footer)|current-continuous-[a-z0-9-]{1,90}-(?:[0-9]{3}|focus)|test-failed-[0-9]+)'
LAYOUT_NAMES = re.compile(
    rf'(?:{COMMON}|page|viewport|zoom|empty-auth-errors|light-zoom|'
    r'volcano-(?:390|1440)-(?:home|left|right|palette)-(?:actual|expected|diff)|'
    r'appearance-(?:default|saved)-[0-9]+|settings-leave-(?:en|ar)-forced-colors|'
    r'dock-focus-(?:compact|landscape|desktop|rtl|rtl-large-text|forced|zoom)-base2-(?:left-menu-toggle|right-utility-toggle|scroll-ascend|scroll-descend)|'
    r'movement-(?:compact|landscape|desktop|rtl|rtl-large-text|forced|zoom)-(?:0|0\.5|1))\.png')
SETTINGS_NAMES = re.compile(
    rf'(?:{COMMON}|settings-release-before-axe|settings-negative-controls-before-axe|'
    r'settings-release-restored-after-controls|settings-release-[a-z0-9-]+-(?:actual|expected|diff))\.png')
WORKSPACE_NAMES = re.compile(
    rf'(?:{COMMON}|workspace-records-selected-(?:edit|saved)-post-assert|workspace-(?:records|schema|imports|exports)-(?:post-assert|'
    r'[a-z0-9-]+-(?:actual|expected|diff)))\.png')


# Exact native output stems for the pinned journey fixture titles/widths.
# Dependency-free source contracts bind the inspected Playwright 1.58.2 naming algorithm.
# Extending this table never permits arbitrary names from the same fixture family.
JOURNEY_CAPTURES = {
    'public-journeys-light-pref-e36d1-keyboard-contact-submission': frozenset(['contact-light-enlarged-keyboard.png']),
    'public-journeys-localized--ff699--shell-and-long-text-reflow': frozenset(['localized-rtl-published.png']),
    'public-journeys-public-jou-844ca-nd-retry-sends-exactly-once': frozenset(['contact-failed.png', 'contact-received.png']),
    'public-journeys-public-jou-2bd68-nd-retry-sends-exactly-once': frozenset(['contact-failed.png', 'contact-received.png']),
    'public-journeys-public-jou-93439-recoverable-service-failure': frozenset(['forgot-receipt.png', 'forgot-unavailable.png']),
    'public-journeys-public-jou-163f6-recoverable-service-failure': frozenset(['forgot-receipt.png', 'forgot-unavailable.png']),
    'public-journeys-public-jou-437d2-ired-token-without-redirect': frozenset(['reset-expired.png', 'reset-mismatch.png']),
    'public-journeys-public-jou-f17a7-ired-token-without-redirect': frozenset(['reset-expired.png', 'reset-mismatch.png']),
    'public-journeys-public-jou-5ff20-d-expired-token-is-explicit': frozenset(['verify-expired.png', 'verify-missing.png']),
    'public-journeys-public-jou-0f88a-d-expired-token-is-explicit': frozenset(['verify-expired.png', 'verify-missing.png']),
    'public-journeys-public-jou-cd331-ionable-and-offers-recovery': frozenset(['login-rejected.png']),
    'public-journeys-public-jou-f0497-ionable-and-offers-recovery': frozenset(['login-rejected.png']),
    'public-journeys-public-jou-0e2cd-and-opens-published-content': frozenset(['published-detail.png', 'search-paginated.png', 'search-populated.png']),
    'public-journeys-public-jou-f5b22-and-opens-published-content': frozenset(['published-detail.png', 'search-paginated.png', 'search-populated.png']),
    'public-journeys-public-jou-46c8c-recovers-without-duplicates': frozenset(['collection-page-failed.png', 'collection-paginated.png']),
    'public-journeys-public-jou-ab0fe-recovers-without-duplicates': frozenset(['collection-page-failed.png', 'collection-paginated.png']),
    'public-journeys-public-jou-ae8b0--instead-of-a-missing-route': frozenset(['journal-populated.png']),
    'public-journeys-public-jou-3f3d6--instead-of-a-missing-route': frozenset(['journal-populated.png']),
    'public-journeys-protected--1ecdc-d-appearance-survive-reload': frozenset(['dashboard-member.png', 'settings-persisted.png']),
    'public-journeys-protected--38b7d-d-appearance-survive-reload': frozenset(['dashboard-member.png', 'settings-persisted.png']),
    'public-journeys-protected--348bb-ent-after-a-fresh-page-load': frozenset(['session-revoked.png']),
    'public-journeys-protected--b0aad-ent-after-a-fresh-page-load': frozenset(['session-revoked.png']),
    'public-journeys-protected--6a8c6--viewer-into-administration': frozenset(['invitation-accepted.png']),
    'public-journeys-protected--8122b--viewer-into-administration': frozenset(['invitation-accepted.png']),
    'public-journeys-protected--0f170-missing-token-cannot-submit': frozenset(['invitation-expired.png']),
    'public-journeys-protected--6d47f-missing-token-cannot-submit': frozenset(['invitation-expired.png']),
    'operations-media-journeys--0084c--visibly-when-refresh-fails': frozenset(['operations-read-only.png', 'operations-stale.png']),
    'operations-media-journeys--6db00--visibly-when-refresh-fails': frozenset(['operations-read-only.png', 'operations-stale.png']),
    'operations-media-journeys--39225-ion-and-preserves-the-asset': frozenset(['media-deletion-blocked.png']),
    'operations-media-journeys--13bc3-ion-and-preserves-the-asset': frozenset(['media-deletion-blocked.png']),
    'workspace-journeys-workspa-ad4ed-cord-without-losing-changes': frozenset(['workspace-import-completed.png', 'workspace-reloaded.png']),
    'workspace-journeys-workspa-e38b3-cord-without-losing-changes': frozenset(['workspace-import-completed.png', 'workspace-reloaded.png']),
    'password-visibility-password-controls-login-390': frozenset(['password-revealed.png', 'password-zoom.png']),
    'password-visibility-password-controls-login-1440': frozenset(['password-revealed.png', 'password-zoom.png']),
    'password-visibility-password-controls-signup-390': frozenset(['password-revealed.png', 'password-zoom.png']),
    'password-visibility-password-controls-signup-1440': frozenset(['password-revealed.png', 'password-zoom.png']),
    'password-visibility-passwo-3d2f7-rd-token-synthetic-only-390': frozenset(['password-revealed.png', 'password-zoom.png']),
    'password-visibility-passwo-1111c-d-token-synthetic-only-1440': frozenset(['password-revealed.png', 'password-zoom.png']),
}


# Standard forced-color invocations are distinct from optional full matrices.
# Exact producer directories bind the pinned titles and chromium-high-contrast project.
HC_PROJECT = 'chromium-high-contrast'
FORCED_PRODUCERS = {
    'media_hc': {
        'media-release-media-detail-fa505-age-and-consequence-context-' + HC_PROJECT: (
            'media detail preserves safe preview usage and consequence context',
            frozenset({'media-detail-ready', 'media-detail-pending', 'media-detail-deleted', 'media-detail-restored'}),
            frozenset({'current-media-detail-top.png', 'current-media-detail.png',
                       'current-media-detail-completed.png', 'current-media-detail-restored.png'}),
            frozenset({'media-detail-' + HC_PROJECT})),
        'media-release-media-picker-72bf8-ontained-in-a-real-workflow-' + HC_PROJECT: (
            'media picker is visually and keyboard contained in a real workflow',
            frozenset({'media-picker'}),
            frozenset({'current-media-picker.png', 'current-media-picker-bottom.png'}),
            frozenset({'media-picker-' + HC_PROJECT})),
        'media-release-media-librar-1b4ce-nsive-and-visually-reviewed-' + HC_PROJECT: (
            'media library is accessible responsive and visually reviewed',
            frozenset({'media-library'}),
            frozenset({'current-media-library.png', *(f'current-media-library-viewport-{i}.png' for i in (0, 2, 4))}),
            frozenset({'media-library-' + HC_PROJECT})),
    },
    'operations_hc': {
        'operations-release-operati-5407b-ponsive-and-visually-stable-' + HC_PROJECT: (
            'operations center is accessible responsive and visually stable',
            frozenset({'operations-center-' + HC_PROJECT, 'operations-cancel'}),
            frozenset({'current-operations-center-' + HC_PROJECT + '.png'}),
            frozenset({'operations-center-' + HC_PROJECT})),
    },
}


def registered_sequence(suite: str, case: str, state: str) -> bool:
    if suite in FORCED_PRODUCERS:
        producer = FORCED_PRODUCERS[suite].get(case)
        return producer is not None and state in producer[1]
    return sequence_evidence.registered(suite, case, state)


def forced_allowed(suite: str, relative: Path) -> bool:
    producer = FORCED_PRODUCERS[suite].get(relative.parts[0])
    if producer is None:
        return False
    name = relative.name
    if name in producer[2] or re.fullmatch(r'test-failed-[0-9]+\.png', name):
        return True
    comparison = re.fullmatch(r'(.+)-(actual|expected|diff)\.png', name)
    if comparison and comparison[1] in producer[3]:
        return True
    if name in {'current-scrollport-top.png', 'current-scrollport-middle.png', 'current-scrollport-footer.png'}:
        return True
    frame = continuous_evidence.FRAME.fullmatch(name)
    if frame:
        state = re.fullmatch(r'current-continuous-(.+)-(?:[0-9]{3}|focus)\.png', name)[1]
        return state == 'current' or state in producer[1]
    sample = re.fullmatch(r'current-scrollport-(.+)-(?:top|middle|footer)\.png', name)
    comparison = sequence_evidence.IMAGE.fullmatch(name)
    return bool((sample and sample[1] in producer[1]) or (comparison and comparison[1] in producer[1]))


def safe(path: Path) -> None:
    if '..' in path.parts or any(p.is_symlink() for p in (path, *path.parents)):
        raise ValueError('traversal or symlink rejected')


def allowed(suite: str, relative: Path) -> bool:
    if len(relative.parts) != 2 or not re.fullmatch(r'[a-zA-Z0-9_-]+', relative.parts[0]):
        return False
    case = relative.parts[0]
    if suite in FORCED_PRODUCERS:
        return forced_allowed(suite, relative)
    transition = re.fullmatch(r'movement-transition-(compact|landscape|desktop|rtl|rtl-large-text|forced|zoom)-(before-disable|after-disable|after-enable-before-close|after-close)\.png', relative.name)
    if transition:
        return suite in ('layout', 'volcano') and case == f'volcano-preservation-reserved-movement-space-{transition[1]}-chromium'
    if suite == 'workspace':
        if workspace_ownership.scenario_for_case(case) is None:
            return False
        continuous = re.fullmatch(r'current-continuous-([a-z0-9-]{1,90})-(?:[0-9]{3}|focus)\.png', relative.name)
        if continuous:
            return workspace_ownership.state_registered(case, continuous[1])
        project = re.escape(workspace_ownership.project_for_case(case))
        named = re.fullmatch(rf'workspace-(records-selected-edit|records-selected-saved|records|schema|imports|exports)-(?:post-assert|{project}-(?:actual|expected|diff))\.png', relative.name)
        if named:
            return workspace_ownership.state_registered(case, 'workspace-' + named[1])
        confirmation = re.fullmatch(r'(workspace-confirm-(?:submit-review|publish|delete|restore))-attempt\.png', relative.name)
        if confirmation:
            return workspace_ownership.scenario_for_case(case) == 'confirmations' and workspace_ownership.state_registered(case, confirmation[1])
        if relative.name.startswith('workspace-'):
            return False
    sample = re.fullmatch(r'current-scrollport-([a-z0-9-]{1,90})-(?:top|middle|footer)\.png', relative.name)
    if sample:
        return sequence_evidence.registered(suite, case, sample[1])
    comparison = sequence_evidence.IMAGE.fullmatch(relative.name)
    if comparison:
        return sequence_evidence.registered(suite,case,comparison[1])
    if suite in ('layout', 'volcano'):
        return any(case.startswith(prefix + '-') for prefix in LAYOUT_CASES) and bool(LAYOUT_NAMES.fullmatch(relative.name))
    if suite == 'journeys':
        stem, _, project = case.rpartition('-')
        if project in {'chromium', 'firefox', 'webkit'} and relative.name in JOURNEY_CAPTURES.get(stem, ()):
            return True
        return case.startswith('public-journeys-public-jou-') and bool(re.fullmatch(
            rf'(?:{COMMON}|(?:contact-received-390|search-paginated-1440)-(?:actual|expected|diff))\.png',relative.name))
    prefix = 'settings-release-' if suite == 'settings' else 'workspace-release-'
    names = SETTINGS_NAMES if suite == 'settings' else WORKSPACE_NAMES
    return case.startswith(prefix) and bool(names.fullmatch(relative.name))


def image_role(name: str) -> str:
    if name == visual_matrix_artifacts.OBSERVATION_NAME:
        return 'media-viewport-diagnostic'
    if confirmation_evidence.NAME.fullmatch(name):
        return 'confirmation-endpoint-diagnostic'
    if name == workspace_ownership.NAME:
        return "workspace-ownership-diagnostic"
    if name == workspace_checkpoints.NAME:
        return "workspace-phase-diagnostic"
    if sequence_evidence.NAME.fullmatch(name):
        return 'sequence-comparison-receipt'
    if continuous_evidence.NAME.fullmatch(name):
        return 'continuous-diagnostic-receipt'
    if continuous_evidence.FRAME.fullmatch(name) and name.endswith('-focus.png'):
        return 'original-focus-context'
    for role in ('actual', 'expected', 'diff'):
        if name.endswith(f'-{role}.png'):
            return f'comparison-{role}'
    if name.startswith('test-failed-'):
        return 'failure-diagnostic'
    return 'current-diagnostic'


class PackagingIncomplete(ValueError):
    """Validated parts exist, but incomplete packaging remains a fatal CI failure."""


def operations_upload_receipt(provenance: dict, environ: dict) -> dict:
    """Bind only the pinned upload action's outputs to this attempt; never read private images."""
    return {'sourceCommit': provenance['sourceCommit'], 'sourceTree': provenance['sourceTree'],
            'requestedHead': provenance['requestedHead'], 'runId': provenance['runId'],
            'attempt': provenance['attempt'], 'nativeOutcome': provenance['outcomes']['operations_hc'],
            'retentionOutcome': environ['SHELL_OPERATIONS_RETAIN_OUTCOME'],
            'uploadOutcome': environ['SHELL_OPERATIONS_UPLOAD_OUTCOME'],
            'artifactName': f"operations-visual-review-{provenance['runId']}-{provenance['attempt']}",
            'artifactId': environ['SHELL_OPERATIONS_ARTIFACT_ID'],
            'artifactDigest': environ['SHELL_OPERATIONS_ARTIFACT_DIGEST']}


def valid_operations_upload(receipt: dict, provenance: dict) -> bool:
    if set(receipt) != {'sourceCommit', 'sourceTree', 'requestedHead', 'runId', 'attempt',
                        'nativeOutcome', 'retentionOutcome', 'uploadOutcome', 'artifactName',
                        'artifactId', 'artifactDigest'} or any(type(v) is not str for v in receipt.values()):
        return False
    if any(receipt[k] != provenance[k] for k in ('sourceCommit', 'sourceTree', 'requestedHead', 'runId', 'attempt')):
        return False
    native = provenance['outcomes']['operations_hc']
    if receipt['nativeOutcome'] != native or receipt['artifactName'] != f"operations-visual-review-{provenance['runId']}-{provenance['attempt']}":
        return False
    if native in ('skipped', 'cancelled'):
        return (receipt['retentionOutcome'] == receipt['uploadOutcome'] == 'skipped'
                and receipt['artifactId'] == receipt['artifactDigest'] == '')
    return (receipt['retentionOutcome'] == receipt['uploadOutcome'] == 'success'
            and re.fullmatch(r'[1-9][0-9]{0,19}', receipt['artifactId']) is not None
            and re.fullmatch(r'[0-9a-f]{64}', receipt['artifactDigest']) is not None)


def stage(sources: dict[str, Path], output: Path, provenance: dict,
          *, operations_upload: dict | None = None) -> None:
    if set(provenance) != {'sourceCommit', 'sourceTree', 'requestedHead', 'runId', 'attempt', 'outcomes'}:
        raise ValueError('unexpected provenance fields')
    safe(output)
    if output.exists():
        raise ValueError('output must be fresh')
    if set(sources) != set(SUITES) or set(provenance['outcomes']) != set(SUITES):
        raise ValueError('exact suite inventory required')
    if any(v not in ('success', 'failure', 'skipped', 'cancelled') for v in provenance['outcomes'].values()):
        raise ValueError('invalid native outcome')
    for field in ('sourceCommit', 'sourceTree', 'requestedHead'):
        if not re.fullmatch('[0-9a-f]{40}', provenance[field]):
            raise ValueError('invalid source identity')
    for field in ('runId', 'attempt'):
        if not re.fullmatch('[0-9]+', provenance[field]):
            raise ValueError('invalid run identity')
    members = []
    rejected = set()
    errors: dict[str, int] = {}
    bound_frames = set()
    owned_frames: set[Path] = set()
    bound_comparisons = set()
    states = {}
    # No generic JSON, report HTML, traces, video, fixtures or source trees are copied.
    for suite, source in sources.items():
        safe(source)
        states[suite] = {'sourcePresent': source.is_dir(), 'captures': 0, 'excludedPngCount': 0,
                         'nativeOutcome': provenance['outcomes'][suite], 'producerExclusions': [], 'unknownExcludedCount': 0}
        # The hosted private mode never enumerates or copies Operations paths.
        # A stale public root is fatal, even if the encrypted upload succeeded.
        if suite == 'operations_hc' and operations_upload is not None:
            if source.exists() or not valid_operations_upload(operations_upload, provenance):
                errors['operations_hc-private-retention'] = 1
            states[suite]['evidenceMode'] = 'encrypted-artifact-only'
            if 'operations_hc-private-retention' not in errors:
                states[suite]['encryptedUpload'] = operations_upload
            continue
        if not source.exists():
            continue
        if not source.is_dir():
            raise ValueError('source must be a directory')
        for path in sorted(source.rglob('*')):
            relative = path.relative_to(source)
            producer = (suite, relative.parts[0])
            if producer in rejected:
                continue
            try:
                safe(path)
                if confirmation_evidence.NAME.fullmatch(path.name):
                    if not confirmation_evidence.registered(suite, relative):
                        continue
                    if not path.is_file() or path.stat().st_size > confirmation_evidence.BUDGET:
                        raise ValueError('oversized confirmation capture receipt')
                    raw = path.read_bytes()
                    confirmation_evidence.validate(raw, path, provenance)
                    owner_path = path.parent / workspace_ownership.NAME
                    safe(owner_path)
                    if not owner_path.is_file() or owner_path.stat().st_size > workspace_ownership.BUDGET:
                        raise ValueError('missing confirmation ownership binding')
                    owner = workspace_ownership.validate(owner_path.read_bytes(), owner_path, provenance)
                    if owner['schemaVersion'] != 2:
                        raise ValueError('confirmation capture proof requires ownership schema 2')
                    members.append((path, f'{suite}/{relative.as_posix()}', len(raw), hashlib.sha256(raw).hexdigest()))
                    continue
                if path.name == workspace_ownership.NAME:
                    if not workspace_ownership.registered(suite, relative):
                        continue
                    if not path.is_file() or path.stat().st_size > workspace_ownership.BUDGET:
                        raise ValueError('oversized workspace ownership receipt')
                    raw = path.read_bytes()
                    data = workspace_ownership.validate(raw, path, provenance)
                    owned_frames.update(path.parent / row['file'] for row in data['frames'])
                    members.append((path, f'{suite}/{relative.as_posix()}', len(raw), hashlib.sha256(raw).hexdigest()))
                    continue
                if path.name == workspace_checkpoints.NAME:
                    if not workspace_checkpoints.registered(suite, relative):
                        continue
                    if not path.is_file() or path.stat().st_size > workspace_checkpoints.BUDGET:
                        raise ValueError('oversized workspace checkpoint')
                    raw = path.read_bytes()
                    workspace_checkpoints.validate(raw, relative.parts[0])
                    members.append((path, f'{suite}/{relative.as_posix()}', len(raw), hashlib.sha256(raw).hexdigest()))
                    continue
                comparison_receipt = sequence_evidence.NAME.fullmatch(path.name)
                if comparison_receipt:
                    rel = path.relative_to(source)
                    if len(rel.parts) != 2 or not registered_sequence(suite,rel.parts[0],comparison_receipt[1]):
                        continue
                    if not path.is_file() or path.stat().st_size > sequence_evidence.BUDGET:
                        raise ValueError('oversized sequence receipt')
                    raw = path.read_bytes()
                    data = sequence_evidence.validate(raw,path,provenance['sourceCommit'],provenance['sourceTree'],project=HC_PROJECT if suite in FORCED_PRODUCERS else None,run=str(provenance['runId']),attempt=str(provenance['attempt']))
                    if suite in FORCED_PRODUCERS and data['binding']['test'] != FORCED_PRODUCERS[suite][relative.parts[0]][0]:
                        raise ValueError('forced-color sequence title mismatch')
                    for row in sequence_evidence.images(data):
                        target = path.parent/row['file']
                        if target in bound_comparisons:
                            raise ValueError('duplicate sequence image binding')
                        bound_comparisons.add(target)
                    members.append((path,f'{suite}/{rel.as_posix()}',len(raw),hashlib.sha256(raw).hexdigest()))
                    continue
                continuous_match = continuous_evidence.NAME.fullmatch(path.name)
                if continuous_match:
                    # Reuse the exact producer directory allowlist, not arbitrary JSON.
                    probe = path.relative_to(source).with_name('current-scrollport-top.png')
                    if not allowed(suite, probe):
                        continue
                    if not path.is_file() or path.stat().st_size > continuous_evidence.BUDGET:
                        raise ValueError('oversized continuous receipt')
                    if suite == 'workspace' and not workspace_ownership.state_registered(relative.parts[0], continuous_match[1]):
                        raise ValueError('workspace continuous state mismatch')
                    if suite in FORCED_PRODUCERS and continuous_match[1] not in FORCED_PRODUCERS[suite][relative.parts[0]][1] | {'current'}:
                        raise ValueError('forced-color continuous state mismatch')
                    raw = path.read_bytes()
                    data = continuous_evidence.validate(raw, path, provenance['sourceCommit'], provenance['sourceTree'], project=workspace_ownership.project_for_case(relative.parts[0]) if suite == 'workspace' else HC_PROJECT if suite in FORCED_PRODUCERS else None, run=str(provenance['runId']), attempt=str(provenance['attempt']))
                    if suite == 'workspace' and data['test'] != workspace_ownership.TITLES[workspace_ownership.scenario_for_case(relative.parts[0])]:
                        raise ValueError('workspace continuous title mismatch')
                    if suite in FORCED_PRODUCERS and data['test'] != FORCED_PRODUCERS[suite][relative.parts[0]][0]:
                        raise ValueError('forced-color continuous title mismatch')
                    for row in continuous_evidence.capture_rows(data):
                        frame = path.parent / row['file']
                        if frame in bound_frames:
                            raise ValueError('duplicate continuous frame binding')
                        bound_frames.add(frame)
                    members.append((path, f'{suite}/{path.relative_to(source).as_posix()}', len(raw), hashlib.sha256(raw).hexdigest()))
                    continue
                if path.name == visual_matrix_artifacts.OBSERVATION_NAME:
                    if (suite != 'media_hc' or len(relative.parts) != 2
                            or relative.parts[0] != visual_matrix_artifacts.MEDIA_CASE + HC_PROJECT):
                        continue
                    if not path.is_file() or path.stat().st_size > visual_matrix_artifacts.OBSERVATION_BUDGET:
                        raise ValueError('oversized media observation')
                    raw = path.read_bytes()
                    if not isinstance(sequence_evidence.strict_json(raw), dict):
                        raise ValueError('invalid media observation root')
                    observation = visual_matrix_artifacts.observations(raw, HC_PROJECT)
                    validated_pngs = {member[0] for member in members if member[0].suffix == '.png'}
                    for row in observation['viewportObservations']:
                        capture = path.parent / f"current-media-library-viewport-{row['cardIndex']}.png"
                        if capture not in validated_pngs:
                            raise ValueError('observation missing corresponding validated viewport PNG')
                    members.append((path, f'{suite}/{relative.as_posix()}', len(raw), hashlib.sha256(raw).hexdigest()))
                    continue
                if not allowed(suite, path.relative_to(source)):
                    if path.suffix == '.png' and path.is_file():
                        states[suite]['excludedPngCount'] += 1
                        rel = path.relative_to(source)
                        # Only known producer-generated attachment copies may disclose names.
                        if (len(rel.parts)==3 and rel.parts[1]=='attachments'
                            and re.fullmatch(r'(?:Rendered-page|page|viewport|zoom|settings-release-before-axe|settings-release-restored-after-controls|settings-negative-controls-before-axe)-[a-f0-9]{40}\.png',rel.name)
                            and allowed(suite,Path(rel.parts[0])/('page.png' if suite in ('layout','volcano') else 'settings-release-before-axe.png'))):
                            if len(states[suite]['producerExclusions']) >= 1024:
                                raise ValueError('producer exclusion inventory bound')
                            states[suite]['producerExclusions'].append({'path':rel.as_posix(),'classification':'known-attachment-copy-excluded'})
                        else:
                            states[suite]['unknownExcludedCount'] += 1
                    continue
                if not path.is_file() or path.stat().st_size > BUDGET:
                    raise ValueError('non-regular or oversized PNG')
                raw = path.read_bytes()
                if not raw.startswith(b'\x89PNG\r\n\x1a\n'):
                    raise ValueError('invalid PNG signature')
                members.append((path, f'{suite}/{path.relative_to(source).as_posix()}',
                                len(raw), hashlib.sha256(raw).hexdigest()))
                states[suite]['captures'] += 1
            except (ValueError, OSError):
                rejected.add(producer)
                errors[suite] = errors.get(suite, 0) + 1
                members = [item for item in members if tuple(Path(item[1]).parts[:2]) != producer]
                bound_frames = {p for p in bound_frames if p.parent != source / relative.parts[0]}
                bound_comparisons = {p for p in bound_comparisons if p.parent != source / relative.parts[0]}
    # Every continuous frame must have a validated original receipt in the same
    # producer directory. Unknown PNGs remain excluded and counted separately.
    unbound = {tuple(Path(item[1]).parts[:2]) for item in members
               if (continuous_evidence.FRAME.fullmatch(item[0].name) and item[0] not in bound_frames and item[0] not in owned_frames)
               or (sequence_evidence.IMAGE.fullmatch(item[0].name) and item[0] not in bound_comparisons)}
    for unbound_producer in unbound:
        errors[unbound_producer[0]] = errors.get(unbound_producer[0], 0) + 1
        members = [item for item in members if tuple(Path(item[1]).parts[:2]) != unbound_producer]
    for suite, producers in FORCED_PRODUCERS.items():
        if suite == 'operations_hc' and operations_upload is not None:
            continue
        if provenance['outcomes'][suite] != 'skipped':
            retained = {Path(name).parts[1] for path, name, *_ in members
                        if name.split('/')[0] == suite and path.suffix == '.png'}
            missing = len(set(producers) - retained)
            if missing:
                errors[suite + '-missing-producer'] = missing
    # Budget rejection is producer-atomic: never retain a receipt after dropping
    # some of its frames. Names/content of rejected producers are not disclosed.
    def reject_last_producer():
        key = tuple(Path(members[-1][1]).parts[:2])
        members[:] = [item for item in members if tuple(Path(item[1]).parts[:2]) != key]
        errors['budget'] = errors.get('budget', 0) + 1

    while members and (len(members) > MAX_FILES or sum(item[2] for item in members) > TOTAL_BYTES
                       or any(len(item[1].encode()) > MAX_PATH_BYTES for item in members)):
        reject_last_producer()
    def metadata_bytes(bucket, index, shards):
        metadata = {**provenance, 'schemaVersion': 2, 'packagingComplete': not errors,
                    'packagingErrors': [{'scope': key, 'rejectedProducerCount': count} for key, count in sorted(errors.items())], 'shard': index, 'shards': shards,
                    'suites': states, 'captureCount': sum(p.suffix == '.png' for p, *_ in members),
                    'diagnosticReceiptCount': sum(p.suffix == '.json' for p, *_ in members),
                    'scope': 'Synthetic diagnostic PNG copies; not approved references or visual acceptance. PNG bytes hashed; confirmation schema 2 images additionally decoded and endpoint-bound. Historical ownership schema 1 is not endpoint proof.',
                    'captures': [{'path': name, 'bytes': count, 'sha256': digest,
                                  'sourceRoot': name.split('/')[0],
                                  'role': image_role(Path(name).name)}
                                 for _, name, count, digest in bucket if Path(name).suffix == '.png'],
                    'diagnostics': [{'path': name, 'bytes': count, 'sha256': digest,
                                     'sourceRoot': name.split('/')[0], 'role': image_role(Path(name).name)}
                                    for _, name, count, digest in bucket if Path(name).suffix == '.json']}
        encoded = (json.dumps(metadata, indent=2) + '\n').encode()
        return encoded

    # Repeated safe exclusion names are optional detail, never capture identities.
    # If their base receipt is too large, retain exact counts and make omission fatal.
    if (len(metadata_bytes([], SLOTS, SLOTS)) > MAX_METADATA
            or any(len(metadata_bytes([item], SLOTS, SLOTS)) > MAX_METADATA for item in members)):
        for state in states.values():
            names = state['producerExclusions']
            if names:
                state['omittedProducerExclusionCount'] = len(names)
                state['producerExclusions'] = []
        errors['exclusion-metadata-budget'] = 1
    if len(metadata_bytes([], SLOTS, SLOTS)) > MAX_METADATA:
        raise ValueError('base metadata exceeds bound')
    while True:
        for suite in states:
            states[suite]['captures'] = sum(Path(name).suffix == '.png' and name.split('/')[0] == suite
                                            for _, name, *_ in members)
        buckets: list[list] = [[]]
        size = 0
        impossible = False
        for item in members:
            if len(metadata_bytes([item], SLOTS, SLOTS)) > MAX_METADATA:
                impossible = True
                break
            if buckets[-1] and (size + item[2] > BUDGET or len(buckets[-1]) >= 2048
                                or len(metadata_bytes(buckets[-1] + [item], SLOTS, SLOTS)) > MAX_METADATA):
                buckets.append([])
                size = 0
            buckets[-1].append(item)
            size += item[2]
        if not impossible and len(buckets) <= SLOTS:
            break
        reject_last_producer()
    for index, bucket in enumerate(buckets):
        encoded = metadata_bytes(bucket, index, len(buckets))
        if len(encoded) > MAX_METADATA:
            raise ValueError('metadata exceeds bound')
        target = output / f'{index:02}'
        target.mkdir(parents=True)
        for path, name, _, digest in bucket:
            destination = target / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, destination)
            if hashlib.sha256(destination.read_bytes()).hexdigest() != digest:
                raise ValueError('source changed during copy')
        (target / 'provenance.json').write_bytes(encoded)
    if errors:
        raise PackagingIncomplete('incomplete bounded packaging; validated parts retained')


def upload_action(output: Path, destination: Path, *, operations_upload: dict | None = None,
                  operations_retention_failed: bool = False) -> None:
    """Only pinned, data-only upload steps for verified bounded shard directories."""
    safe(output)
    safe(destination)
    if output != Path('.artifacts/shell-png') or destination != Path('.artifacts/shell-upload-action') or destination.exists():
        raise ValueError('unexpected upload action path')
    shards = list(output.iterdir())
    if any(not re.fullmatch(r'[0-9]{2,3}', p.name) for p in shards):
        raise ValueError('unexpected shard name')
    shards.sort(key=lambda p: int(p.name))
    if not 1 <= len(shards) <= SLOTS:
        raise ValueError('shell artifact count bound')
    steps = []
    for index, shard in enumerate(shards):
        safe(shard)
        if shard.name != f'{index:02}' or not shard.is_dir():
            raise ValueError('unexpected shell shard')
        metadata = shard / 'provenance.json'
        safe(metadata)
        if not metadata.is_file() or metadata.stat().st_size > MAX_METADATA:
            raise ValueError('missing shard provenance')
        data = json.loads(metadata.read_bytes())
        rows = data['captures'] + data['diagnostics']
        if operations_upload is not None:
            state = data['suites']['operations_hc']
            if (state['evidenceMode'] != 'encrypted-artifact-only' or state['captures'] != 0
                    or state['nativeOutcome'] != data['outcomes']['operations_hc']
                    or any(row['path'].split('/')[0] == 'operations_hc' for row in rows)):
                raise ValueError('private Operations evidence must not enter shell upload')
            failed = any(row['scope'] == 'operations_hc-private-retention' for row in data['packagingErrors'])
            if failed != operations_retention_failed:
                raise ValueError('private Operations retention disposition changed')
            if failed:
                if data['packagingComplete'] is not False or 'encryptedUpload' in state:
                    raise ValueError('inconsistent private Operations retention failure')
            elif (not valid_operations_upload(operations_upload, data)
                  or state.get('encryptedUpload') != operations_upload):
                raise ValueError('private Operations upload binding changed')
        if len(rows) > 2048 or sum(r['bytes'] for r in rows) > BUDGET:
            raise ValueError('shell shard payload bound')
        expected = {'provenance.json', *(r['path'] for r in rows)}
        actual = set()
        for path in shard.rglob('*'):
            safe(path)
            if path.is_file():
                actual.add(path.relative_to(shard).as_posix())
        if actual != expected:
            raise ValueError('unexpected shell upload content')
        for row in rows:
            path = shard / row['path']
            if path.stat().st_size != row['bytes'] or hashlib.sha256(path.read_bytes()).hexdigest() != row['sha256']:
                raise ValueError('shell upload identity mismatch')
        steps.append({'name': f'Retain shell shard {index:02}', 'if': 'always()',
                      'uses': 'actions/upload-artifact@b7c566a772e6b6bfb58ed0dc250532a479d7789f',
                      'with': {'name': f'shell-png-{index:02}-' + '${{ github.run_id }}-${{ github.run_attempt }}',
                               'path': f'.artifacts/shell-png/{index:02}/', 'compression-level': 0,
                               'if-no-files-found': 'error', 'retention-days': 7}})
    destination.mkdir(parents=True)
    (destination/'action.yml').write_text(json.dumps({'name':'Bounded shell evidence','description':'Exact synthetic capture shards',
        'runs':{'using':'composite','steps':steps}},indent=2)+'\n')


def main() -> None:
    def git(value: str) -> str:
        return subprocess.check_output(['git', 'rev-parse', value], text=True, timeout=10).strip()

    run = os.environ['GITHUB_RUN_ID']
    attempt = os.environ['GITHUB_RUN_ATTEMPT']
    if not re.fullmatch('[0-9]+', run) or not re.fullmatch('[0-9]+', attempt):
        raise ValueError('invalid run identity')
    sources = {'layout': Path(f'.artifacts/layout-109/ci-{run}-{attempt}-layout'),
               'volcano': Path(f'.artifacts/layout-109/ci-{run}-{attempt}-volcano'),
               'settings': Path('.artifacts/settings-121/release'),
               'workspace': Path('.artifacts/workspace-124'),
               'journeys': Path(f'.artifacts/journeys-ci-{run}-{attempt}-journeys'),
               'media_hc': Path(f'.artifacts/forced-colors-ci-{run}-{attempt}-media'),
               'operations_hc': Path(f'.artifacts/forced-colors-ci-{run}-{attempt}-operations')}
    failure = None
    try:
        provenance = {
            'sourceCommit': git('HEAD'), 'sourceTree': git('HEAD^{tree}'),
            'requestedHead': os.environ['SHELL_REQUESTED_HEAD'], 'runId': run, 'attempt': attempt,
            'outcomes': {suite: os.environ[f'SHELL_{suite.upper()}_OUTCOME'] for suite in SUITES},
        }
        # Mandatory for the hosted entry point: missing action outputs become a
        # failed receipt, rather than falling back to the legacy public producer.
        upload = operations_upload_receipt(provenance, {
            key: os.environ.get(key, '') for key in ('SHELL_OPERATIONS_RETAIN_OUTCOME',
                 'SHELL_OPERATIONS_UPLOAD_OUTCOME', 'SHELL_OPERATIONS_ARTIFACT_ID',
                 'SHELL_OPERATIONS_ARTIFACT_DIGEST')
        })
        operations_retention_failed = (sources['operations_hc'].exists()
                                       or not valid_operations_upload(upload, provenance))
        stage(sources, Path('.artifacts/shell-png'), provenance, operations_upload=upload)
    except PackagingIncomplete as error:
        failure = error
    upload_action(Path('.artifacts/shell-png'), Path('.artifacts/shell-upload-action'), operations_upload=upload,
                  operations_retention_failed=operations_retention_failed)
    with Path(os.environ['GITHUB_OUTPUT']).open('a') as stream:
        stream.write('upload_ready=true\n')
    if failure:
        raise failure



if __name__ == '__main__':
    main()
