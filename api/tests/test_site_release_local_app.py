from dataclasses import replace
from typing import Literal, cast
from uuid import UUID

import pytest
from starlette.testclient import TestClient

from api.services.lifecycle_release import ActiveSiteRelease, ReleaseManifest, ReleaseServingState
from api.site_manifest import load_runtime_manifest
from api.site_release_local_app import LocalReleaseConfig, build_local_release_app

SITE = 'journey-reference'
PORT = 58449
AUTHOR = f'journey.example:{PORT}'
PROFILE, PROFILE_DIGEST = load_runtime_manifest(SITE)
CONFIG = LocalReleaseConfig(SITE, PROFILE_DIGEST, PORT, enabled=True)


def client(app, *, peer='127.0.0.1', listener='127.0.0.1', mount_path=''):
    return TestClient(
        app,
        base_url=f'http://{listener}:{PORT}',
        root_path=mount_path,
        client=(peer, 40057),
        headers={'Host': AUTHOR},
        follow_redirects=False,
    )


def state(title='Release A', *, generation=1):
    manifest = ReleaseManifest(
        {
            'schemaVersion': 1,
            'pages': {
                '/': {'title': title, 'bodyText': 'Exact release content'},
                '/about': {'title': 'About'},
            },
            'navigation': [{'label': 'About', 'path': '/about'}],
            'metadata': {'/': {'title': 'Pilot home', 'indexable': True}},
            'redirects': {'/old': {'targetPath': '/about', 'statusCode': 308}},
            'media': {},
            'sourceRevisions': {
                'site': PROFILE_DIGEST,
                'seo': '9' * 64,
                'pages': {
                    '/': {'recordId': str(UUID(int=1)), 'revision': 1},
                    '/about': {'recordId': str(UUID(int=2)), 'revision': 1},
                },
                'media': {},
            },
        }
    )
    return ReleaseServingState(
        SITE, 'active', ActiveSiteRelease(SITE, generation, UUID(int=1), manifest)
    )


def test_default_off_does_not_load_profile_or_read_database(monkeypatch):
    def reject(*_, **__):
        pytest.fail('default-off listener must not read site data')

    monkeypatch.setattr('api.site_release_local_app.load_runtime_manifest', reject)
    app = build_local_release_app(config=replace(CONFIG, enabled=False), read_state=reject)
    response = client(app).get('/')
    assert response.status_code == 404
    assert 'disabled' in response.text and response.headers['cache-control'].startswith('no-store')
    assert client(build_local_release_app()).get('/').status_code == 404


@pytest.mark.parametrize(
    'config,environment',
    [
        (replace(CONFIG, profile_digest='a' * 64), 'test'),
        (replace(CONFIG, profile_id='ember-studio'), 'test'),
        (replace(CONFIG, profile_id='not-found'), 'test'),
        (replace(CONFIG, profile_id='journey-reference '), 'test'),
        (replace(CONFIG, port=80), 'test'),
        (replace(CONFIG, mode=cast(Literal['managed', 'legacy'], 'automatic')), 'test'),
        (CONFIG, 'production'),
    ],
)
def test_bad_digest_profile_listener_or_environment_disables_pilot(config, environment):
    with pytest.raises(ValueError):
        build_local_release_app(config=config, environment=environment)


def test_real_hostname_and_alias_configuration_are_not_accepted(monkeypatch):
    invalid = {**PROFILE, 'domains': [{'host': 'example.com', 'kind': 'canonical'}]}
    monkeypatch.setattr(
        'api.site_release_local_app.load_runtime_manifest', lambda _: (invalid, PROFILE_DIGEST)
    )
    with pytest.raises(ValueError, match='profile_invalid'):
        build_local_release_app(config=CONFIG)


def test_exact_host_and_loopback_peer_are_both_mandatory_before_db_read():
    calls = []
    app = build_local_release_app(
        config=CONFIG, read_state=lambda tenant: calls.append(tenant) or state()
    )
    allowed = client(app)
    for headers in (
        {'Host': f'preview.journey.example:{PORT}'},
        {'Host': f'learn.northstar.example:{PORT}'},
        {'Host': f'ember.example:{PORT}'},
        {'Host': 'journey.example'},
        {'Host': f'journey.example.:{PORT}'},
        {'Host': '127.0.0.1'},
        {'Host': f'journey.example:{PORT + 1}'},
        {'Forwarded': f'host={AUTHOR};for=127.0.0.1'},
        {'X-Forwarded-Host': AUTHOR},
        {'X-Forwarded-For': '127.0.0.1'},
        {'X-Tenant-Id': SITE},
        [('Host', AUTHOR), ('Host', AUTHOR)],
    ):
        assert allowed.get('/', headers=headers).status_code == 421
    assert client(app, peer='203.0.113.10').get('/').status_code == 421
    assert client(app, listener='0.0.0.0').get('/').status_code == 421
    assert client(app, mount_path='/alias').get('/alias/').status_code == 421
    assert calls == []
    assert allowed.get('/').status_code == 200
    assert calls == [SITE]


def test_legacy_and_unavailable_are_distinct_without_fallback_or_alias():
    def legacy(_):
        return ReleaseServingState(SITE, 'legacy')

    local_legacy = build_local_release_app(config=replace(CONFIG, mode='legacy'), read_state=legacy)
    response = client(local_legacy).get('/')
    assert response.status_code == 404 and 'Legacy content is not served' in response.text
    for state_reader in (
        legacy,
        lambda _: ReleaseServingState(SITE, 'unavailable'),
        lambda _: replace(state(), site_id='other-site'),
    ):
        response = client(build_local_release_app(config=CONFIG, read_state=state_reader)).get('/')
        assert response.status_code == 503
        assert 'Legacy' not in response.text and 'Exact release content' not in response.text
    response = client(
        build_local_release_app(config=replace(CONFIG, mode='legacy'), read_state=lambda _: state())
    ).get('/')
    assert response.status_code == 503


def test_route_and_headers_are_bounded_read_only_and_noindex():
    calls = []
    app = build_local_release_app(
        config=CONFIG, read_state=lambda tenant: calls.append(tenant) or state()
    )
    browser = client(app)
    for path in ('/%2Fabout', '/about?untrusted=1', '/%2E/about'):
        assert browser.get(path).status_code == 400
    assert browser.request('GET', '/', content=b'unexpected').status_code == 400
    assert browser.post('/').status_code == 405
    assert calls == []
    home = browser.get('/')
    assert home.status_code == 200 and 'Exact release content' in home.text and calls == [SITE]
    assert home.headers['x-robots-tag'] == 'noindex, nofollow'
    assert home.headers['cache-control'] == 'no-store, max-age=0'
    assert browser.head('/').content == b''
    assert browser.head('/').headers['etag'] == home.headers['etag']
    redirect = browser.get('/old')
    assert redirect.status_code == 308 and redirect.headers['location'] == '/about'
    for path in ('/missing', '/openapi.json', '/api/settings', '/about/', '/release-media/01'):
        assert browser.get(path).status_code == 404
    assert 'Disallow: /' in browser.get('/robots.txt').text
    assert '<loc>' not in browser.get('/sitemap.xml').text
