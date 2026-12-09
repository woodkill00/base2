"""Canonical immutable input for a site's complete public release."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from uuid import UUID

from api.security.tenant_context import tenant_cache_key

_DIGEST = re.compile(r'[a-f0-9]{64}\Z')
_SEGMENT = re.compile(r'[a-zA-Z0-9][a-zA-Z0-9_.~-]{0,62}\Z')
_RESERVED = frozenset({'api', 'admin', 'account', 'health', 'internal', 'ops', 'preview', 'release-media'})
_MAX_BYTES = 512 * 1024
_MAX_ITEMS = 200


class ReleaseError(ValueError):
    """A stable outcome only; no source paths or private manifest content."""


def digest(value: object) -> str:
    if not isinstance(value, str) or not _DIGEST.fullmatch(value):
        raise ReleaseError('site_release_digest_invalid')
    return value


def public_path(value: object) -> str:
    if value == '/':
        return '/'
    if not isinstance(value, str) or not value.startswith('/') or len(value) > 200:
        raise ReleaseError('site_release_path_invalid')
    rest = value[1:].split('/')
    if not all(_SEGMENT.fullmatch(part) for part in rest) or rest[0].casefold() in _RESERVED:
        raise ReleaseError('site_release_path_invalid')
    if value.casefold() in {'/robots.txt', '/sitemap.xml'}:
        raise ReleaseError('site_release_path_invalid')
    return value


def _bounded_json(value: object, remaining: list[int], depth: int = 0) -> None:
    remaining[0] -= 1
    if depth > 12 or remaining[0] < 0:
        raise ReleaseError('site_release_manifest_invalid')
    if value is None or isinstance(value, bool):
        return
    if type(value) is int and -(2**53) < value < 2**53:
        return
    if isinstance(value, str) and len(value) <= 16000 and '\0' not in value:
        return
    if isinstance(value, list) and len(value) <= _MAX_ITEMS:
        for element in value:
            _bounded_json(element, remaining, depth + 1)
        return
    if isinstance(value, dict) and len(value) <= _MAX_ITEMS:
        for key, element in value.items():
            if not isinstance(key, str) or not 1 <= len(key) <= 200 or '\0' in key:
                raise ReleaseError('site_release_manifest_invalid')
            _bounded_json(element, remaining, depth + 1)
        return
    raise ReleaseError('site_release_manifest_invalid')


def _release_payload(raw: object) -> bytes:
    keys = {'schemaVersion', 'pages', 'navigation', 'metadata', 'redirects', 'media'}
    if not isinstance(raw, dict) or set(raw) not in (keys, keys | {'sourceRevisions'}):
        raise ReleaseError('site_release_manifest_invalid')
    if type(raw['schemaVersion']) is not int or raw['schemaVersion'] != 1:
        raise ReleaseError('site_release_manifest_version')
    # Fail safely on encoding, excessive nesting, non-JSON values, and huge trees.
    _bounded_json(raw, [20000])
    try:
        payload = json.dumps(raw, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode(
            'utf-8'
        )
    except (TypeError, UnicodeError, ValueError):
        raise ReleaseError('site_release_manifest_invalid') from None
    if len(payload) > _MAX_BYTES:
        raise ReleaseError('site_release_manifest_too_large')
    pages, nav = raw['pages'], raw['navigation']
    metadata, redirects, media = raw['metadata'], raw['redirects'], raw['media']
    if (
        not all(isinstance(item, dict) for item in (pages, metadata, redirects, media))
        or '/' not in pages
        or not isinstance(nav, list)
    ):
        raise ReleaseError('site_release_manifest_invalid')
    for key, page in pages.items():
        public_path(key)
        if not isinstance(page, dict):
            raise ReleaseError('site_release_page_invalid')
    for key, meta in metadata.items():
        public_path(key)
        if key not in pages or not isinstance(meta, dict):
            raise ReleaseError('site_release_metadata_invalid')
    for link in nav:
        if (
            not isinstance(link, dict)
            or set(link) != {'label', 'path'}
            or not isinstance(link['label'], str)
            or not 1 <= len(link['label'].strip()) <= 120
            or public_path(link['path']) not in pages
        ):
            raise ReleaseError('site_release_navigation_invalid')
    for source, route in redirects.items():
        public_path(source)
        if (
            source in pages
            or not isinstance(route, dict)
            or set(route) != {'targetPath', 'statusCode'}
            or public_path(route['targetPath']) not in pages
            or type(route['statusCode']) is not int
            or route['statusCode'] not in (301, 302, 307, 308)
        ):
            raise ReleaseError('site_release_redirect_invalid')
    if 'sourceRevisions' in raw:
        _source_revisions(raw['sourceRevisions'], pages, media)
    for reference, exact_digest in media.items():
        try:
            if str(UUID(reference)) != reference:
                raise ValueError
        except ValueError:
            raise ReleaseError('site_release_media_invalid') from None
        digest(exact_digest)
    return payload


def _source_revisions(source, pages, media) -> None:
    error = 'site_release_source_revisions_invalid'
    if not isinstance(source, dict) or set(source) != {'site', 'seo', 'pages', 'media'}:
        raise ReleaseError(error)
    digest(source['site'])
    digest(source['seo'])
    sources, objects = source['pages'], source['media']
    if not isinstance(sources, dict) or not isinstance(objects, dict):
        raise ReleaseError(error)
    if sources.keys() != pages.keys() or objects.keys() != media.keys():
        raise ReleaseError(error)
    for entry in sources.values():
        if not isinstance(entry, dict) or set(entry) != {'recordId', 'revision'}:
            raise ReleaseError(error)
        try:
            valid_id = (
                isinstance(entry['recordId'], str)
                and str(UUID(entry['recordId'])) == entry['recordId']
            )
        except ValueError:
            valid_id = False
        if not valid_id or not (type(entry['revision']) is int and 0 < entry['revision'] < 2**31):
            raise ReleaseError(error)
    if not all(type(version) is int and 0 < version < 2**31 for version in objects.values()):
        raise ReleaseError(error)


@dataclass(frozen=True, init=False)
class ReleaseManifest:
    """The bytes own the snapshot; every accessor returns a fresh projection."""

    canonical: bytes
    digest: str

    def __init__(self, value: object):
        payload = _release_payload(value)
        object.__setattr__(self, 'canonical', payload)
        object.__setattr__(self, 'digest', hashlib.sha256(payload).hexdigest())

    @classmethod
    def from_stored(cls, value: object, expected_digest: str) -> ReleaseManifest:
        manifest = cls(value)
        if digest(expected_digest) != manifest.digest:
            raise ReleaseError('site_release_integrity_failed')
        return manifest

    def payload(self) -> dict:
        return json.loads(self.canonical)

    def diff(self, prior: ReleaseManifest | None) -> dict[str, list[str]]:
        """Only changed surface/route keys, not unreleased page bodies."""
        before = prior.payload() if prior else {}
        after = self.payload()
        changes = {}
        for name in ('pages', 'metadata', 'redirects', 'media'):
            a, b = before.get(name, {}), after[name]
            a_refs = (
                before.get('sourceRevisions', {}).get(name, {})
                if name in ('pages', 'media')
                else {}
            )
            b_refs = (
                after.get('sourceRevisions', {}).get(name, {}) if name in ('pages', 'media') else {}
            )
            changes[name] = sorted(
                key
                for key in a.keys() | b.keys()
                if a.get(key) != b.get(key) or a_refs.get(key) != b_refs.get(key)
            )
        changes['navigation'] = (
            ['navigation'] if before.get('navigation', []) != after['navigation'] else []
        )
        return changes


@dataclass(frozen=True)
class ActiveSiteRelease:
    site_id: str
    generation: int
    release_id: UUID
    manifest: ReleaseManifest

    @property
    def digest(self) -> str:
        return self.manifest.digest

    def cache_key(self, surface: str, key: str) -> str:
        suffix = hashlib.sha256(key.encode('utf-8')).hexdigest()
        return tenant_cache_key(
            'site-release',
            self.site_id,
            self.generation,
            self.release_id,
            self.digest,
            surface,
            suffix,
        )


@dataclass(frozen=True)
class ReleaseServingState:
    """Result of one tenant-bound pointer query, never a per-resource lookup."""

    site_id: str
    mode: str
    snapshot: ActiveSiteRelease | None = None
