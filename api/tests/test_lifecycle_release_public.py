from dataclasses import replace
from uuid import UUID

import pytest
from psycopg2 import OperationalError

from api.services.lifecycle_release import ActiveSiteRelease, ReleaseManifest, ReleaseServingState
from api.services.lifecycle_release_capture import (
    CaptureSelection,
    ComposerReference,
    MediaReference,
    NavigationLink,
    PageReference,
    PublicComposerRevision,
    PublicMediaRevision,
    PublicPageRevision,
    PublicRedirect,
    PublishedSiteSource,
    SeoPage,
    build_captured_manifest,
)
from api.services.lifecycle_release_public import (
    AdmittedPublicSite,
    ExactPublicAsset,
    read_public_release,
)

SITE = 'pilot-a'
PROFILE = 'a' * 64
SEO = 'f' * 64
FIRST_RELEASE = UUID(int=1)
HOME = PageReference('/', UUID(int=1), 1)
ABOUT = PageReference('/about', UUID(int=2), 1)
IMAGE = MediaReference(UUID(int=3), 2, 'e' * 64)
ADMISSION = AdmittedPublicSite(
    SITE, 'managed', PROFILE, 'site.example.test', '%s | Pilot', 'Site summary', True
)


@pytest.fixture
def projection_lanes():
    pytest.importorskip('api.services.site_lifecycle_seo')
    return pytest.importorskip('api.services.page_composer')


def proposed(*, home_title='Home', media=False, staged=None, image=IMAGE):
    scope = CaptureSelection(
        SITE,
        PROFILE,
        SEO,
        (HOME, ABOUT),
        (image,) if media else (),
        (staged.reference,) if staged else (),
    )
    source = PublishedSiteSource(
        SITE,
        PROFILE,
        SEO,
        (
            PublicPageRevision(SITE, HOME, 'published', False, home_title, '', '<img src=x>'),
            PublicPageRevision(SITE, ABOUT, 'published', False, 'About', '', 'About this site'),
        ),
        (NavigationLink('About', '/about'),),
        (
            SeoPage('/', 'Our home', 'Summary', '/', True, image.asset_id if media else None),
            SeoPage('/about', 'About us', '', '/about', True),
        ),
        (PublicRedirect('/old', '/about', 308),),
        (PublicMediaRevision(SITE, image, 'ready', 'public', False),) if media else (),
        (staged,) if staged else (),
    )
    return build_captured_manifest(site_id=SITE, selection=scope, source=source)


def serving(manifest=None, generation=1, release_id=FIRST_RELEASE):
    return ReleaseServingState(
        SITE, 'active', ActiveSiteRelease(SITE, generation, release_id, manifest or proposed())
    )


def test_only_agreeing_explicit_opt_out_can_delegate_to_legacy():
    state = ReleaseServingState(SITE, 'legacy')
    assert (
        read_public_release(
            site=replace(ADMISSION, release_mode='legacy'), path='/any', read_state=lambda _: state
        ).disposition
        == 'legacy'
    )
    responses = [
        read_public_release(site=ADMISSION, path='/', read_state=lambda _: state),
        read_public_release(
            site=replace(ADMISSION, release_mode='legacy'), path='/', read_state=lambda _: serving()
        ),
        read_public_release(
            site=ADMISSION, path='/', read_state=lambda _: ReleaseServingState(SITE, 'unavailable')
        ),
        read_public_release(
            site=ADMISSION, path='/', read_state=lambda _: replace(serving(), site_id='other-site')
        ),
        read_public_release(
            site=ADMISSION,
            path='/',
            read_state=lambda _: replace(
                serving(), snapshot=replace(serving().snapshot, site_id='other-site')
            ),
        ),
    ]
    assert all(result.status == 503 and result.disposition == 'handled' for result in responses)


def test_db_error_never_falls_back_or_leaks_details():
    def offline(_):
        raise OperationalError('private db host')

    result = read_public_release(site=ADMISSION, path='/', read_state=offline)
    assert result.status == 503 and b'private db host' not in result.body


@pytest.mark.parametrize(
    'path', ['/draft', '/%2F', '//evil.example', '/api/private', '/about#draft', '/unknown/']
)
def test_unknown_reserved_or_ambiguous_managed_path_never_delegates(projection_lanes, path):
    result = read_public_release(site=ADMISSION, path=path, read_state=lambda _: serving())
    assert result.status == 404 and result.disposition == 'handled'
    assert dict(result.headers)['Cache-Control'].startswith('no-store')


def test_single_snapshot_binds_html_seo_nav_redirect_and_sitemap(projection_lanes):
    calls = []

    def read(site):
        calls.append(site)
        assert len(calls) == 1
        return serving()

    home = read_public_release(site=ADMISSION, path='/', read_state=read)
    assert calls == [SITE]
    assert home.status == 200
    assert b'<title>Our home</title>' in home.body
    assert b'&lt;img src=x&gt;' in home.body and b'<img src=x>' not in home.body
    assert b'rel="canonical" href="https://site.example.test/"' in home.body
    assert b'<a href="/about">About</a>' in home.body
    redirect = read_public_release(site=ADMISSION, path='/old', read_state=lambda _: serving())
    assert redirect.status == 308
    assert dict(redirect.headers)['Location'] == '/about'
    assert dict(redirect.headers)['Cache-Control'].startswith('no-store')
    sitemap = read_public_release(
        site=ADMISSION, path='/sitemap.xml', read_state=lambda _: serving()
    )
    assert sitemap.status == 200
    assert b'https://site.example.test/about' in sitemap.body and b'/old' not in sitemap.body
    assert dict(sitemap.headers)['Content-Type'].startswith('application/xml')


def test_head_and_rollback_generation_invalidate_even_when_bytes_restore(projection_lanes):
    generations = [
        serving(),
        serving(proposed(home_title='Second release'), 2, UUID(int=5)),
        serving(generation=3),
    ]
    first, second, restored = [
        read_public_release(site=ADMISSION, path='/', read_state=lambda _tenant, fresh=state: fresh)
        for state in generations
    ]
    assert first.body == restored.body and first.body != second.body
    assert len({dict(res.headers)['ETag'] for res in (first, second, restored)}) == 3
    head = read_public_release(
        site=ADMISSION, path='/', read_state=lambda _: generations[2], method='HEAD'
    )
    assert head.body == b''
    assert dict(head.headers) == dict(restored.headers)
    post = read_public_release(
        site=ADMISSION, path='/', read_state=lambda _: generations[2], method='POST'
    )
    assert post.status == 405 and dict(post.headers)['Allow'] == 'GET, HEAD'


def test_exact_profile_digest_required_and_no_private_page_fields(projection_lanes):
    invalid = read_public_release(
        site=replace(ADMISSION, site_revision='b' * 64), path='/', read_state=lambda _: serving()
    )
    assert invalid.status == 503
    raw = proposed().payload()
    raw['pages']['/']['settingsSecret'] = 'classified'
    invalid = read_public_release(
        site=ADMISSION, path='/', read_state=lambda _: serving(ReleaseManifest(raw))
    )
    assert invalid.status == 503 and b'classified' not in invalid.body


def test_public_composer_and_exact_asset_are_closed_and_scoped(projection_lanes):
    staged = projection_lanes.StagedComposerRevision.model_validate(
        {
            'pageId': str(HOME.record_id),
            'revision': 4,
            'layout': {
                'schemaVersion': 1,
                'blocks': [
                    {
                        'id': str(UUID(int=9)),
                        'kind': 'hero',
                        'title': 'A team',
                        'text': '<form method=post>',
                        'assetId': str(IMAGE.asset_id),
                        'imageAlt': 'Team photo',
                    },
                    {
                        'id': str(UUID(int=10)),
                        'kind': 'contact',
                        'title': 'Contact us',
                        'text': 'Say hello',
                    },
                ],
            },
        }
    )
    composer = PublicComposerRevision(
        SITE, ComposerReference('/', staged.pageId, staged.revision), staged
    )
    manifest = proposed(media=True, staged=composer)
    assert manifest.payload()['pages']['/']['composer']['revision'] == 4
    with pytest.raises(ValueError, match='source_unavailable'):
        proposed(media=True, staged=replace(composer, site_id='other-site'))
    with pytest.raises(ValueError, match='source_stale'):
        proposed(
            media=True, staged=replace(composer, reference=replace(composer.reference, revision=3))
        )

    calls = []

    def resolver(active, asset, version, digest):
        calls.append((active.site_id, active.generation, asset, version, digest))
        return ExactPublicAsset(asset, version, digest, 'image/png')

    response = read_public_release(
        site=ADMISSION, path='/', read_state=lambda _: serving(manifest), resolve_asset=resolver
    )
    assert response.status == 200
    assert calls == [(SITE, 1, IMAGE.asset_id, IMAGE.object_version, IMAGE.sha256)]
    assert b'A team' in response.body and b'og:image' in response.body
    assert b'alt="Team photo"' in response.body and b'src="/release-media/' in response.body
    assert b'<form method=post>' not in response.body
    assert b'href="/contact"' not in response.body
    withheld = read_public_release(site=ADMISSION, path='/', read_state=lambda _: serving(manifest))
    assert withheld.status == 200 and b'release-media' not in withheld.body
    stale = read_public_release(
        site=ADMISSION,
        path='/',
        read_state=lambda _: serving(manifest),
        resolve_asset=lambda *args: ExactPublicAsset(IMAGE.asset_id, 1, IMAGE.sha256, 'image/png'),
    )
    assert stale.status == 503 and b'Team photo' not in stale.body


def test_composer_requires_exact_canonical_page_at_selected_path(projection_lanes):
    # A valid layout from another page cannot be captured for this public path,
    # even when both the selected composer reference and staged version agree.
    staged = projection_lanes.StagedComposerRevision(
        pageId=ABOUT.record_id, revision=2, layout={'schemaVersion': 1, 'blocks': []}
    )
    swapped = PublicComposerRevision(SITE, ComposerReference('/', ABOUT.record_id, 2), staged)
    with pytest.raises(ValueError, match='source_stale'):
        proposed(staged=swapped)
    with pytest.raises(ValueError, match='source_unavailable'):
        proposed(staged=replace(swapped, site_id='other-site'))


def test_composer_uses_release_bound_layout_and_photo_after_rollback(projection_lanes):
    updated_image = replace(IMAGE, object_version=3, sha256='d' * 64)

    def reviewed(revision, title, image):
        staged = projection_lanes.StagedComposerRevision(
            pageId=HOME.record_id,
            revision=revision,
            layout={'schemaVersion': 1, 'blocks': [{
                'id': str(UUID(int=20)),
                'kind': 'hero',
                'title': title,
                'assetId': str(image.asset_id),
                'imageAlt': f'Reviewed photo {revision}',
            }]},
        )
        return proposed(
            media=True, image=image,
            staged=PublicComposerRevision(SITE, ComposerReference('/', HOME.record_id, revision), staged),
        )

    older = reviewed(1, 'Approved A', IMAGE)
    newer = reviewed(2, 'Approved B', updated_image)
    calls = []

    def inspector(active, asset, version, digest):
        calls.append((active.release_id, active.generation, asset, version, digest))
        return ExactPublicAsset(asset, version, digest, 'image/png')

    states = [
        (serving(older, 1, FIRST_RELEASE), IMAGE, b'Approved A', b'Approved B', b'Reviewed photo 1'),
        (serving(newer, 2, UUID(int=2)), updated_image, b'Approved B', b'Approved A', b'Reviewed photo 2'),
        (serving(older, 3, FIRST_RELEASE), IMAGE, b'Approved A', b'Approved B', b'Reviewed photo 1'),
    ]
    for state, image, allowed, hidden, alt in states:
        response = read_public_release(
            site=ADMISSION, path='/', read_state=lambda _: state, resolve_asset=inspector
        )
        assert response.status == 200 and allowed in response.body and hidden not in response.body
        assert b'alt="' + alt + b'"' in response.body
        assert calls[-1] == (
            state.snapshot.release_id, state.snapshot.generation, image.asset_id,
            image.object_version, image.sha256,
        )
    assert len(calls) == 3
