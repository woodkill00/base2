from dataclasses import replace
from uuid import UUID

import pytest

from api.services.lifecycle_release import ReleaseError, ReleaseManifest
from api.services.lifecycle_release_capture import NavigationLink, PublicRedirect, SeoPage
from api.tests.test_lifecycle_release_capture import ABOUT, HOME, SELECTION, SOURCE, build
from api.tests.test_site_release_local_app import CONFIG, build_local_release_app, client, state


@pytest.mark.parametrize('redirects', [
    (PublicRedirect('/Settings/guide', '/about', 308),),
    (PublicRedirect('/old', '/about', 302),),
    (PublicRedirect('/old', '/about', 308), PublicRedirect('/older', '/old', 301)),
])
def test_capture_rejects_unservable_redirects(redirects):
    with pytest.raises(ReleaseError, match='site_release_source_unavailable'):
        build(source=replace(SOURCE, redirects=redirects))


def test_capture_rejects_reserved_inventory_and_canonical_cycles():
    reserved = replace(ABOUT, path='/Settings/guide')
    with pytest.raises(ReleaseError, match='site_release_source_unavailable'):
        build(
            replace(SELECTION, pages=(HOME, reserved)),
            replace(SOURCE, pages=(SOURCE.pages[0], replace(SOURCE.pages[1], reference=reserved)),
                    navigation=(NavigationLink('Protected', reserved.path),), seo=(), redirects=()),
        )
    with pytest.raises(ReleaseError, match='site_release_source_unavailable'):
        build(source=replace(SOURCE, seo=(
            SeoPage('/', 'Home', '', '/about', True), replace(SOURCE.seo[0], canonical_path='/'),
        ), redirects=()))


def test_capture_keeps_distinct_public_path_and_canonical_alias():
    mixed = replace(ABOUT, path='/Company/About')
    result = build(
        replace(SELECTION, pages=(HOME, mixed)),
        replace(SOURCE, pages=(SOURCE.pages[0], replace(SOURCE.pages[1], reference=mixed)),
                navigation=(NavigationLink('About', mixed.path),),
                seo=(SeoPage('/', 'About home', '', mixed.path, True),),
                redirects=(PublicRedirect('/old', mixed.path, 301),)),
    ).payload()
    assert result['metadata']['/']['canonicalPath'] == '/Company/About'
    assert result['redirects']['/old'] == {'targetPath': '/Company/About', 'statusCode': 301}


def _with_manifest(original, payload, **changes):
    return replace(original, snapshot=replace(
        original.snapshot, manifest=ReleaseManifest(payload), **changes
    ))


def test_loopback_rejects_inconsistent_snapshots_and_restores_exact_seo():
    a = state()
    b = state('Release B', generation=2)
    payload = b.snapshot.manifest.payload()
    payload['metadata']['/'] = {
        'title': 'Reviewed B', 'description': 'Second approved description',
        'canonicalPath': '/about', 'indexable': True,
    }
    payload['redirects']['/old'] = {'targetPath': '/', 'statusCode': 301}
    b_bad_redirect = _with_manifest(b, payload)
    payload['redirects']['/old'] = {'targetPath': '/about', 'statusCode': 301}
    b = _with_manifest(b, payload, release_id=UUID(int=2))
    foreign = replace(b, snapshot=replace(b.snapshot, site_id='someone-else'))
    stale = b.snapshot.manifest.payload()
    stale['sourceRevisions']['site'] = 'e' * 64
    drift = a.snapshot.manifest.payload()
    drift['pages']['/Settings/guide'] = {'title': 'Not a public page'}
    drift['navigation'].append({'label': 'Not a public link', 'path': '/Settings/guide'})
    drift['sourceRevisions']['pages']['/Settings/guide'] = {
        'recordId': str(UUID(int=3)), 'revision': 1,
    }
    unapproved = (foreign, _with_manifest(b, stale), b_bad_redirect, _with_manifest(a, drift))
    current = a
    app = build_local_release_app(config=CONFIG, read_state=lambda _: current)
    with client(app) as browser:
        home_a = browser.get('/')
        assert home_a.status_code == 200 and '<title>Pilot home</title>' in home_a.text
        assert browser.get('/old').status_code == 308
        for current in unapproved:
            for path in ('/', '/old', '/sitemap.xml', '/Settings/guide'):
                bad = browser.get(path)
                assert bad.status_code == 503
                assert 'Reviewed B' not in bad.text and 'Not a public' not in bad.text
        current = a
        assert browser.get('/').headers['etag'] == home_a.headers['etag']

        current = b
        home_b = browser.get('/')
        assert home_b.status_code == 200 and '<title>Reviewed B</title>' in home_b.text
        assert 'Second approved description' in home_b.text
        assert 'rel="canonical" href="https://journey.example/about"' in home_b.text
        assert home_b.headers['x-robots-tag'] == 'noindex, nofollow'
        redirect = browser.get('/old')
        assert redirect.status_code == 301 and redirect.headers['location'] == '/about'
        assert '<loc>' not in browser.get('/sitemap.xml').text

        current = replace(a, snapshot=replace(a.snapshot, generation=3))
        rollback = browser.get('/', headers={'If-None-Match': home_a.headers['etag']})
        assert rollback.status_code == 200 and rollback.content == home_a.content
        assert len({row.headers['etag'] for row in (home_a, home_b, rollback)}) == 3
        head = browser.head('/')
        assert head.content == b'' and head.headers['etag'] == rollback.headers['etag']
        assert browser.get('/old').status_code == 308


def test_active_sitemap_redirect_and_share_image_have_one_release_identity():
    from api.services.lifecycle_release_public import ExactPublicAsset, read_public_release
    from api.tests.test_lifecycle_release_public import ADMISSION, FIRST_RELEASE, IMAGE, proposed, serving

    alternate = replace(IMAGE, object_version=3, sha256='d' * 64)
    a = proposed(media=True)
    raw = a.payload()
    raw['media'][str(IMAGE.asset_id)] = alternate.sha256
    raw['sourceRevisions']['media'][str(IMAGE.asset_id)] = alternate.object_version
    raw['metadata']['/']['indexable'] = False
    raw['redirects']['/old'] = {'targetPath': '/', 'statusCode': 301}
    b = ReleaseManifest(raw)
    seen = []

    def inspect(snapshot, asset, version, digest):
        seen.append((snapshot.generation, asset, version, digest))
        return ExactPublicAsset(asset, version, digest, 'image/png')

    observations = []
    for snapshot, expected in (
        (serving(a, 1, FIRST_RELEASE), IMAGE),
        (serving(b, 2, UUID(int=2)), alternate),
        (serving(a, 3, FIRST_RELEASE), IMAGE),
    ):
        def project(path):
            return read_public_release(
                site=ADMISSION, path=path, read_state=lambda _: snapshot, resolve_asset=inspect
            )

        begin = len(seen)
        home, sitemap, redirect = (project(path) for path in ('/', '/sitemap.xml', '/old'))
        assert home.status == sitemap.status == 200
        assert b'property="og:image"' in home.body
        assert seen[begin:] == [(snapshot.snapshot.generation, expected.asset_id,
                                expected.object_version, expected.sha256)] * 3
        observations.append((sitemap.body, redirect.status, dict(redirect.headers)['Location']))
    assert observations[0] == observations[2]
    assert b'<loc>https://site.example.test/</loc>' in observations[0][0]
    assert b'<loc>https://site.example.test/</loc>' not in observations[1][0]
    assert observations[0][1:] == (308, '/about')
    assert observations[1][1:] == (301, '/')
