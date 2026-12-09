from dataclasses import replace
from hashlib import sha256
import re
from struct import pack
from urllib.parse import urlsplit
from uuid import UUID
from zlib import compress, crc32

import pytest

from api.services.lifecycle_release import ActiveSiteRelease, ReleaseError, ReleaseManifest
from api.services.lifecycle_release_public import ExactPublicAsset, ExactPublicAssetBytes
from api.site_release_local_app import build_local_release_app
from api.tests.test_site_release_local_app import CONFIG, SITE, client, state

ASSET = UUID(int=500)


def png(red):
    def chunk(name, payload):
        return pack('!I', len(payload)) + name + payload + pack('!I', crc32(name + payload))

    return (
        b'\x89PNG\r\n\x1a\n'
        + chunk(b'IHDR', pack('!2I5B', 1, 1, 8, 6, 0, 0, 0))
        + chunk(b'IDAT', compress(bytes((0, red, 0, 0, 255))))
        + chunk(b'IEND', b'')
    )


def released(title, *, generation, rendition):
    candidate = state(title, generation=generation)
    stored = candidate.snapshot.manifest.payload()
    stored['pages']['/']['mediaIds'] = [str(ASSET)]
    stored['metadata']['/']['shareMediaId'] = str(ASSET)
    stored['media'] = {str(ASSET): sha256(png(rendition)).hexdigest()}
    stored['sourceRevisions']['media'] = {str(ASSET): rendition}
    snapshot = ActiveSiteRelease(SITE, generation, UUID(int=rendition), ReleaseManifest(stored))
    return replace(candidate, snapshot=snapshot)


def inspect(snapshot, asset_id, version, digest):
    return ExactPublicAsset(asset_id, version, digest, 'image/png', len(png(version)))


def bytes_for(snapshot, asset_id, version, digest):
    body = png(version)
    return ExactPublicAssetBytes(
        snapshot.site_id, snapshot.release_id, snapshot.generation,
        inspect(snapshot, asset_id, version, digest), len(body), body,
    )


def image_path(response):
    tag = re.search(r'<meta property="og:image" content="([^"]+)">', response.text)
    assert tag
    return urlsplit(tag[1]).path


def test_asset_bytes_are_scoped_to_each_release_generation_and_not_reused_on_rollback():
    first = released('Release A', generation=1, rendition=10)
    second = released('Release B', generation=2, rendition=20)
    restored = replace(first, snapshot=replace(first.snapshot, generation=3))
    current = [first]
    state_reads, byte_reads = [], []

    def read(site):
        state_reads.append(site)
        return current[0]

    def content(*args):
        byte_reads.append(args[0].generation)
        return bytes_for(*args)

    browser = client(build_local_release_app(
        config=CONFIG, read_state=read, resolve_asset=inspect, read_asset=content,
    ))
    first_home = browser.get('/')
    first_path = image_path(first_home)
    first_image = browser.get(first_path)
    assert first_image.status_code == 200 and first_image.content == png(10)
    assert first_image.headers['content-type'] == 'image/png'
    assert first_image.headers['content-length'] == str(len(png(10)))
    assert first_image.headers['cache-control'] == 'no-store, max-age=0'
    assert first_image.headers['x-content-type-options'] == 'nosniff'
    head = browser.head(first_path)
    assert not head.content and head.headers['etag'] == first_image.headers['etag']
    assert head.headers['content-length'] == first_image.headers['content-length']

    current[0] = second
    second_home = browser.get('/', headers={'If-None-Match': first_home.headers['etag']})
    assert second_home.status_code == 200 and 'Release B' in second_home.text
    second_path = image_path(second_home)
    assert browser.get(first_path).status_code == 404
    second_image = browser.get(second_path, headers={'If-None-Match': first_image.headers['etag']})
    assert second_image.status_code == 200 and second_image.content == png(20)
    assert second_image.headers['etag'] != first_image.headers['etag']

    current[0] = restored
    final_home = browser.get('/', headers={'If-None-Match': first_home.headers['etag']})
    assert final_home.status_code == 200 and 'Release A' in final_home.text
    assert final_home.headers['etag'] not in {first_home.headers['etag'], second_home.headers['etag']}
    final_path = image_path(final_home)
    assert len({first_path, second_path, final_path}) == 3
    assert browser.get(first_path).status_code == browser.get(second_path).status_code == 404
    assert browser.get(final_path.rsplit('/', 1)[0] + '/' + 'b' * 64).status_code == 404
    final_image = browser.get(final_path, headers={'If-None-Match': first_image.headers['etag']})
    assert final_image.status_code == 200 and final_image.content == first_image.content
    assert final_image.headers['etag'] not in {first_image.headers['etag'], second_image.headers['etag']}
    assert state_reads == [SITE] * 11
    assert byte_reads == [1, 1, 2, 3]  # no byte lookup for replaced or forged paths
    assert browser.post('/contact', json={'message': 'No submission route'}).status_code == 405


@pytest.mark.parametrize('corrupt', (
    lambda item: replace(item, site_id='foreign-site'),
    lambda item: replace(item, release_id=UUID(int=201)),
    lambda item: replace(item, generation=3),
    lambda item: replace(item, identity=replace(item.identity, object_version=404)),
    lambda item: replace(item, identity=replace(item.identity, content_digest='a' * 64)),
    lambda item: replace(item, identity=replace(item.identity, media_type='image/svg+xml')),
    lambda item: replace(item, identity=replace(item.identity, media_type='image/jpeg')),
    lambda item: replace(item, content_length=item.content_length + 1),
    lambda item: replace(item, body=b'Not the attested image'),
))
def test_wrong_or_corrupt_asset_proof_never_returns_content(corrupt):
    snapshot = released('Release A', generation=1, rendition=10)
    browser = client(build_local_release_app(
        config=CONFIG, read_state=lambda _: snapshot,
        resolve_asset=inspect, read_asset=lambda *args: corrupt(bytes_for(*args)),
    ))
    response = browser.get(image_path(browser.get('/')))
    assert response.status_code == 503 and response.headers['cache-control'] == 'no-store, max-age=0'
    assert response.headers.get('etag') is None and response.content != png(10)


def test_no_default_asset_delivery_and_explicit_reader_may_refuse_missing_or_revoked_asset():
    current = released('Release A', generation=1, rendition=10)
    routed = client(build_local_release_app(
        config=CONFIG, read_state=lambda _: current,
        resolve_asset=inspect, read_asset=lambda *_: None,
    ))
    path = image_path(routed.get('/'))
    assert routed.get(path).status_code == 404
    unmounted = client(build_local_release_app(config=CONFIG, read_state=lambda _: current))
    assert unmounted.get(path).status_code == 404
    assert '/release-media/' not in unmounted.get('/').text
    with pytest.raises(ValueError, match='adapter_pair_required'):
        build_local_release_app(config=CONFIG, resolve_asset=inspect)
    with pytest.raises(ReleaseError, match='path_invalid'):
        ReleaseManifest({**current.snapshot.manifest.payload(), 'redirects': {
            '/release-media/repurposed': {'targetPath': '/', 'statusCode': 307},
        }})
