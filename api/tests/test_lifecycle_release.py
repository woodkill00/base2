from copy import deepcopy
from uuid import uuid4

import pytest

from api.services.lifecycle_release import (
    ActiveSiteRelease,
    ReleaseError,
    ReleaseManifest,
    public_path,
)


def sample(title='Pilot'):
    return {
        'schemaVersion': 1,
        'pages': {'/': {'title': title}, '/about': {'body': 'Information'}},
        'navigation': [{'path': '/about', 'label': 'About'}],
        'metadata': {'/about': {'title': 'About'}},
        'redirects': {'/old': {'targetPath': '/about', 'statusCode': 308}},
        'media': {'aaaaaaaa-aaaa-4aaa-aaaa-aaaaaaaaaaaa': 'f' * 64},
    }


def test_snapshot_is_immutable_and_stable():
    original = sample()
    manifest = ReleaseManifest(original)
    reordered = {key: original[key] for key in reversed(original)}
    assert ReleaseManifest(reordered).digest == manifest.digest
    original['pages']['/']['title'] = 'Changed'
    manifest.payload()['pages']['/']['title'] = 'Another mutable copy'
    assert manifest.payload()['pages']['/']['title'] == 'Pilot'
    with pytest.raises(ReleaseError, match='integrity_failed'):
        ReleaseManifest.from_stored(original, manifest.digest)


@pytest.mark.parametrize(
    'path',
    ['//another.test', '/foo/?bar', '/p#part', '/a/%2F', '/a/..', '/ops', '/API/test', '/p/'],
)
def test_public_paths_reject_noncanonical_or_reserved_routes(path):
    with pytest.raises(ReleaseError, match='path_invalid'):
        public_path(path)


@pytest.mark.parametrize('target', ['/old', '/elsewhere', 'https://other.invalid', '/admin'])
def test_redirects_are_same_release_pages(target):
    value = sample()
    value['redirects']['/old']['targetPath'] = target
    with pytest.raises(ReleaseError):
        ReleaseManifest(value)


def test_manifest_diff_is_names_only():
    before = ReleaseManifest(sample())
    value = deepcopy(sample())
    value['pages']['/about']['body'] = 'Draft not disclosed by diff'
    assert ReleaseManifest(value).diff(before) == {
        'pages': ['/about'],
        'metadata': [],
        'redirects': [],
        'media': [],
        'navigation': [],
    }


def test_cache_namespace_changes_after_rollback_and_by_site():
    manifest = ReleaseManifest(sample())
    same_release = uuid4()
    first = ActiveSiteRelease('pilot-a', 1, same_release, manifest)
    rolled_back = ActiveSiteRelease('pilot-a', 3, same_release, manifest)
    other = ActiveSiteRelease('pilot-b', 1, same_release, manifest)
    keys = {x.cache_key('page', '/about') for x in (first, rolled_back, other)}
    assert len(keys) == 3
    assert all(':/about' not in key for key in keys)


def test_snapshot_bounds_aggregate_user_text():
    value = sample()
    value['pages'] = {'/': {}, **{f'/page-{i}': {'body': 'a' * 10000} for i in range(100)}}
    with pytest.raises(ReleaseError, match='too_large'):
        ReleaseManifest(value)
