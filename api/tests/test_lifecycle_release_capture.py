from dataclasses import replace
from datetime import UTC, datetime
from uuid import UUID

import pytest

from api.services.lifecycle_release import ReleaseError, ReleaseManifest
from api.services.lifecycle_release_capture import (
    RELEASE_CHECKS,
    CaptureSelection,
    MediaReference,
    NavigationLink,
    PageReference,
    PublicMediaRevision,
    PublicPageRevision,
    PublicRedirect,
    PublishedSiteSource,
    SeoPage,
    VerifiedReleaseReport,
    build_captured_manifest,
    verified_health,
)

SITE = 'pilot-a'
HOME = PageReference('/', UUID(int=1), 1)
ABOUT = PageReference('/about', UUID(int=2), 1)
IMAGE = MediaReference(UUID(int=3), 2, 'a' * 64)
SELECTION = CaptureSelection(SITE, 'b' * 64, 'c' * 64, (HOME, ABOUT), (IMAGE,))
SOURCE = PublishedSiteSource(
    SITE,
    SELECTION.site_revision,
    SELECTION.seo_revision,
    (
        PublicPageRevision(SITE, HOME, 'published', False, 'Home', '', 'Literal page text'),
        PublicPageRevision(
            SITE, ABOUT, 'published', False, 'About', '', 'About us', (IMAGE.asset_id,)
        ),
    ),
    (NavigationLink('Home', '/'), NavigationLink('About', '/about')),
    (SeoPage('/about', 'About', 'Team', '/about', True, IMAGE.asset_id),),
    (PublicRedirect('/old', '/about', 308),),
    (PublicMediaRevision(SITE, IMAGE, 'ready', 'public', False),),
)


def build(selection=SELECTION, source=SOURCE):
    return build_captured_manifest(site_id=SITE, selection=selection, source=source)


def test_order_insensitive_exact_source_and_ordered_navigation():
    manifest = build()
    reordered = build(
        replace(SELECTION, pages=(ABOUT, HOME)), replace(SOURCE, pages=SOURCE.pages[::-1])
    )
    assert manifest.digest == reordered.digest
    assert (
        manifest.digest != build(source=replace(SOURCE, navigation=SOURCE.navigation[::-1])).digest
    )
    payload = manifest.payload()
    assert payload['pages']['/about']['bodyText'] == 'About us'
    assert payload['media'] == {str(IMAGE.asset_id): IMAGE.sha256}
    assert payload['sourceRevisions']['media'] == {str(IMAGE.asset_id): IMAGE.object_version}
    assert payload['sourceRevisions']['pages']['/']['recordId'] == str(HOME.record_id)
    assert ReleaseManifest.from_stored(payload, manifest.digest).digest == manifest.digest


def test_revision_change_alone_changes_candidate_identity_and_diff():
    manifest = build()
    updated = replace(HOME, revision=2)
    selection = replace(SELECTION, pages=(updated, ABOUT))
    source = replace(SOURCE, pages=(replace(SOURCE.pages[0], reference=updated), SOURCE.pages[1]))
    actual = build(selection, source)
    assert actual.payload()['pages'] == manifest.payload()['pages']
    assert actual.digest != manifest.digest
    assert actual.diff(manifest)['pages'] == ['/']


@pytest.mark.parametrize(
    'source',
    [
        replace(SOURCE, site_id='other-site'),
        replace(SOURCE, site_revision='f' * 64),
        replace(SOURCE, seo_revision='f' * 64),
        replace(SOURCE, pages=(SOURCE.pages[0],)),
        replace(SOURCE, pages=(SOURCE.pages[0], SOURCE.pages[0])),
        replace(SOURCE, pages=(replace(SOURCE.pages[0], state='draft'), SOURCE.pages[1])),
        replace(SOURCE, pages=(replace(SOURCE.pages[0], deleted=True), SOURCE.pages[1])),
        replace(SOURCE, pages=(replace(SOURCE.pages[0], site_id='other-site'), SOURCE.pages[1])),
        replace(
            SOURCE,
            pages=(replace(SOURCE.pages[0], reference=replace(HOME, revision=2)), SOURCE.pages[1]),
        ),
        replace(SOURCE, media=()),
        replace(SOURCE, media=(replace(SOURCE.media[0], status='quarantined'),)),
        replace(SOURCE, media=(replace(SOURCE.media[0], visibility='private'),)),
        replace(SOURCE, media=(replace(SOURCE.media[0], removed=True),)),
        replace(SOURCE, media=(replace(SOURCE.media[0], site_id='other-site'),)),
        replace(
            SOURCE, media=(replace(SOURCE.media[0], reference=replace(IMAGE, sha256='f' * 64)),)
        ),
        replace(
            SOURCE, media=(replace(SOURCE.media[0], reference=replace(IMAGE, object_version=1)),)
        ),
        replace(SOURCE, seo=(replace(SOURCE.seo[0], share_media_id=UUID(int=5)),)),
        replace(SOURCE, seo=(replace(SOURCE.seo[0], canonical_path='/unknown'),)),
    ],
)
def test_same_site_complete_current_public_inputs_required(source):
    with pytest.raises(ReleaseError, match='site_release_source_'):
        build(source=source)


def test_preserves_candidate_fingerprint_without_allowing_malformed_provenance():
    value = build().payload()
    del value['sourceRevisions']['pages']['/']
    with pytest.raises(ReleaseError, match='source_revisions_invalid'):
        ReleaseManifest(value)


def test_only_bound_complete_verifier_report_can_contribute_health():
    ref = UUID(int=4)
    report = VerifiedReleaseReport(
        SITE,
        ref,
        'a' * 64,
        'b' * 64,
        datetime.now(UTC),
        tuple((name, 'passed') for name in sorted(RELEASE_CHECKS)),
    )
    opts = dict(site_id=SITE, release_id=ref, manifest_digest='a' * 64, artifact_digest='b' * 64)
    assert verified_health(report, **opts) is True
    failed = replace(
        report,
        checks=(('native-release-gates', 'failed'),)
        + tuple(item for item in report.checks if item[0] != 'native-release-gates'),
    )
    assert verified_health(failed, **opts) is False
    for result in (
        {'siteId': SITE, 'healthy': True},
        replace(report, site_id='other-site'),
        replace(report, release_id=UUID(int=5)),
        replace(report, manifest_digest='f' * 64),
        replace(report, artifact_digest='f' * 64),
        replace(report, completed_at=datetime.now()),
        replace(report, checks=report.checks[:-1]),
        replace(report, checks=report.checks[:-1] + report.checks[:1]),
        replace(report, checks=report.checks[:-1] + (('unrelated-job', 'passed'),)),
    ):
        with pytest.raises(ReleaseError, match='evidence_invalid'):
            verified_health(result, **opts)
