"""Unmounted drive for release-backed HTML, local redirects and sitemap.

The server—not request headers, URL parameters or cookies—must supply the
admitted site and its immutable release-bound profile.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from hashlib import sha256
from html import escape
import re
from typing import Annotated, Literal
from uuid import UUID

from psycopg2 import Error as DatabaseError
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from api.security.tenant_context import canonical_tenant_id
from api.services.lifecycle_release import (
    ActiveSiteRelease,
    ReleaseError,
    ReleaseManifest,
    ReleaseServingState,
    digest,
    public_path,
)

_TTL = 'no-store, max-age=0'
_MIME = 'text/html; charset=utf-8'
_ALLOWED_ASSETS = frozenset({'image/avif', 'image/jpeg', 'image/png', 'image/webp'})
_MAX_PUBLIC_ASSET = 8 * 1024 * 1024
_ASSET_PATH = re.compile(r'/release-media/([a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12})/([a-f0-9]{64})\Z')


class _Closed(BaseModel):
    model_config = ConfigDict(extra='forbid')


class PublicPage(_Closed):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=240)]
    excerpt: Annotated[str, StringConstraints(max_length=2000)] = ''
    bodyText: Annotated[str, StringConstraints(max_length=16000)] = ''
    mediaIds: Annotated[list[UUID], Field(max_length=64)] = Field(default_factory=list)
    # Validated against the canonical closed composer v1 catalog before use.
    composer: dict | None = None


class PublicSeoFields(_Closed):
    title: Annotated[str, StringConstraints(max_length=180)] | None = None
    description: Annotated[str, StringConstraints(max_length=500)] | None = None
    canonicalPath: Annotated[str, StringConstraints(max_length=200)] | None = None
    indexable: Annotated[bool, Field(strict=True)] = False
    shareMediaId: UUID | None = None


@dataclass(frozen=True)
class AdmittedPublicSite:
    site_id: str
    # Both sides must agree before dispatch can opt into or out of the release driver.
    release_mode: Literal['legacy', 'managed']
    site_revision: str
    canonical_host: str
    title_template: str
    description: str
    indexing_enabled: bool = False


@dataclass(frozen=True)
class ExactPublicAsset:
    asset_id: UUID
    object_version: int
    content_digest: str
    media_type: str
    content_length: int | None = None


@dataclass(frozen=True)
class ExactPublicAssetBytes:
    """Bytes returned only by a trusted, current-public, bounded asset reader."""

    site_id: str
    release_id: UUID
    generation: int
    identity: ExactPublicAsset
    content_length: int
    body: bytes


AssetResolver = Callable[[ActiveSiteRelease, UUID, int, str], ExactPublicAsset | None]
AssetReader = Callable[[ActiveSiteRelease, UUID, int, str], ExactPublicAssetBytes | None]


@dataclass(frozen=True)
class PublicReleaseResponse:
    # Only this explicit result may proceed to an existing legacy dispatcher.
    disposition: Literal['legacy', 'handled']
    status: int | None
    body: bytes
    headers: tuple[tuple[str, str], ...]


class _ProjectionInvalid(ValueError):
    pass


def _response(status: int, *, body=b'', mime=_MIME, etag=None, location=None, head=False):
    headers = [
        ('Content-Type', mime),
        ('Cache-Control', _TTL),
        ('X-Content-Type-Options', 'nosniff'),
        (
            'Content-Security-Policy',
            "default-src 'none'; img-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
        ),
        ('Content-Length', str(len(body))),
    ]
    if location:
        headers.append(('Location', location))
    if etag:
        headers.append(('ETag', etag))
    return PublicReleaseResponse('handled', status, b'' if head else body, tuple(headers))


def _error(status, *, head=False):
    bodies = {
        404: b'<!doctype html><html lang="en"><title>Page not found</title><main><h1>Page not found</h1></main></html>',
        503: b'<!doctype html><html lang="en"><title>Site unavailable</title><main><h1>Site unavailable</h1></main></html>',
    }
    return _response(status, body=bodies[status], head=head)


def _asset_source(manifest: dict, asset_id: UUID) -> tuple[int, str] | None:
    asset = str(asset_id)
    stored = manifest['media'].get(asset)
    version = manifest['sourceRevisions']['media'].get(asset)
    if stored is None or type(version) is not int or version <= 0:
        return None
    return version, digest(stored)


def _asset_path(snapshot: ActiveSiteRelease, asset_id: UUID, version: int, exact_digest: str) -> str:
    stamp = snapshot.cache_key('asset', f'{asset_id}:{version}:{exact_digest}')
    return f'/release-media/{asset_id}/{sha256(stamp.encode()).hexdigest()}'


def _verify_asset(identity: object, asset_id: UUID, version: int, exact_digest: str) -> ExactPublicAsset:
    if (
        not isinstance(identity, ExactPublicAsset)
        or identity.asset_id != asset_id
        or type(identity.object_version) is not int
        or identity.object_version != version
        or identity.content_digest != exact_digest
        or identity.media_type not in _ALLOWED_ASSETS
    ):
        raise _ProjectionInvalid('public_asset_not_bound')
    return identity


def _bound_asset(
    snapshot: ActiveSiteRelease, manifest: dict, asset_id: UUID, resolve_asset: AssetResolver | None,
) -> str | None:
    source = _asset_source(manifest, asset_id)
    if source is None:
        raise _ProjectionInvalid('public_asset_not_bound')
    if resolve_asset is None:
        return None
    inspected = resolve_asset(snapshot, asset_id, *source)
    if inspected is None:
        return None
    _verify_asset(inspected, asset_id, *source)
    return _asset_path(snapshot, asset_id, *source)


def _bound_manifest(snapshot: ActiveSiteRelease, site: AdmittedPublicSite) -> dict:
    manifest = snapshot.manifest.payload()
    if 'sourceRevisions' not in manifest or manifest['sourceRevisions']['site'] != digest(
        site.site_revision
    ):
        raise _ProjectionInvalid('profile_revision_mismatch')
    return manifest


def _project_asset(
    snapshot, site, path, head, resolve_asset: AssetResolver | None, read_asset: AssetReader | None,
):
    match = _ASSET_PATH.fullmatch(path)
    if match is None or resolve_asset is None or read_asset is None:
        return _error(404, head=head)
    manifest = _bound_manifest(snapshot, site)
    asset_id = UUID(match[1])
    source = _asset_source(manifest, asset_id)
    if source is None or path != _asset_path(snapshot, asset_id, *source):
        return _error(404, head=head)
    expected = resolve_asset(snapshot, asset_id, *source)
    if expected is None:
        return _error(404, head=head)
    expected = _verify_asset(expected, asset_id, *source)
    if type(expected.content_length) is not int or not 0 < expected.content_length <= _MAX_PUBLIC_ASSET:
        raise _ProjectionInvalid('public_asset_not_bound')
    materialized = read_asset(snapshot, asset_id, *source)
    if materialized is None:
        return _error(404, head=head)
    if (
        not isinstance(materialized, ExactPublicAssetBytes)
        or materialized.site_id != snapshot.site_id
        or materialized.release_id != snapshot.release_id
        or type(materialized.generation) is not int
        or materialized.generation != snapshot.generation
        or type(materialized.content_length) is not int
    ):
        raise _ProjectionInvalid('public_asset_not_bound')
    identity = _verify_asset(materialized.identity, asset_id, *source)
    body = materialized.body
    if (
        type(body) is not bytes
        or materialized.content_length != len(body)
        or identity != expected
        or expected.content_length != len(body)
        or sha256(body).hexdigest() != identity.content_digest
    ):
        raise _ProjectionInvalid('public_asset_not_bound')
    representation = (
        f'{snapshot.cache_key("public-asset-bytes", path)}\0'
        f'{identity.media_type}\0{expected.content_length}\0{identity.content_digest}'
    )
    tag = sha256(representation.encode()).hexdigest()
    return _response(200, body=body, mime=identity.media_type, etag=f'"{tag}"', head=head)


def _paragraph(value: str) -> str:
    return f'<p>{escape(value)}</p>' if value else ''


def _approved_composer(staged):
    # Use M4's exact schema, never arbitrary HTML, plugin callbacks, or a draft renderer.
    from api.services.page_composer import StagedComposerRevision

    revision = StagedComposerRevision.model_validate(staged)
    if revision.revision <= 0:
        raise _ProjectionInvalid('composer_revision_invalid')
    return revision


def _compose(revision, *, contact_visible: bool, image):
    rendered = []
    for block in revision.layout.blocks:
        pieces = [f'<section><h2>{escape(block.title)}</h2>']
        if block.kind in ('hero', 'contact'):
            pieces.append(_paragraph(block.text))
        if block.kind == 'hero' and block.assetId:
            src = image(block.assetId)
            if src:
                pieces.append(
                    f'<img src="{escape(src, quote=True)}" alt="{escape(block.imageAlt, quote=True)}">'
                )
        elif block.kind == 'services':
            pieces.append('<ul>')
            for service in block.items:
                pieces.append(
                    f'<li><h3>{escape(service.title)}</h3>{_paragraph(service.text)}</li>'
                )
            pieces.append('</ul>')
        elif block.kind == 'faq':
            for item in block.items:
                pieces.append(
                    f'<details><summary>{escape(item.question)}</summary>{_paragraph(item.answer)}</details>'
                )
        elif block.kind == 'contact' and contact_visible:
            pieces.append('<p><a href="/contact">Contact</a></p>')
        rendered.append(''.join(pieces) + '</section>')
    return ''.join(rendered)


def _project(snapshot, site, path, head, resolve_asset):
    # Canonical SEO/redirect compiler comes from M5; import only for opted-in sites.
    from api.services.site_lifecycle_seo import (
        ReleasePage,
        ReviewedRedirect,
        SeoDefaults,
        SeoOverride,
        project_active_seo,
    )

    manifest = _bound_manifest(snapshot, site)
    raw_pages = manifest['pages']
    pages = {key: PublicPage.model_validate(raw) for key, raw in raw_pages.items()}
    composers = {
        key: _approved_composer(page.composer)
        for key, page in pages.items()
        if page.composer is not None
    }
    resolved = {}

    def image(asset_id):
        if asset_id not in resolved:
            resolved[asset_id] = _bound_asset(snapshot, manifest, asset_id, resolve_asset)
        return resolved[asset_id]

    managed_pages = []
    # SEO defaults are trusted per-release config; unspecified pages default to noindex.
    for key, page in pages.items():
        meta = PublicSeoFields.model_validate(manifest['metadata'].get(key, {}))
        share = image(meta.shareMediaId) if meta.shareMediaId else None
        managed_pages.append(
            ReleasePage(
                key,
                page.title,
                True,
                meta.indexable,
                SeoOverride(
                    title=meta.title or None,
                    description=meta.description or None,
                    canonical_path=meta.canonicalPath,
                    share_image_path=share,
                ),
            )
        )
    defaults = SeoDefaults(
        site.canonical_host,
        site.title_template,
        site.description,
        site.indexing_enabled,
    )
    revision_key = snapshot.cache_key('seo', 'manifest')
    revision = sha256(revision_key.encode()).hexdigest()
    seo = project_active_seo(
        site_id=site.site_id,
        active_revision=revision,
        manifest_site_id=snapshot.site_id,
        manifest_revision=revision,
        opted_in=True,
        defaults=defaults,
        pages=tuple(managed_pages),
        redirects=tuple(
            ReviewedRedirect(key, route['targetPath'], route['statusCode'])
            for key, route in manifest['redirects'].items()
        ),
        approved_media_paths=tuple(path for path in resolved.values() if path is not None),
    )

    # An older stored snapshot with reserved-route drift must not surface those
    # paths via navigation or disagree with the sitemap about eligibility.
    if seo.pages.keys() != pages.keys():
        raise _ProjectionInvalid('public_seo_route_inventory_mismatch')

    def active_response(status, *, body=b'', mime=_MIME, location=None):
        # No browser/CDN reuse on the public URI. The exact revision ETag is
        # for downstream invalidation/diagnostics; never return 304 here.
        namespace = snapshot.cache_key('public-read', path)
        response_hash = sha256(
            namespace.encode()
            + b'\0'
            + str(status).encode()
            + b'\0'
            + body
            + b'\0'
            + (location or '').encode()
        ).hexdigest()
        return _response(
            status, body=body, mime=mime, location=location, etag=f'"{response_hash}"', head=head
        )

    if path == '/sitemap.xml':
        return active_response(200, body=seo.sitemap_xml(), mime='application/xml; charset=utf-8')
    if path == '/robots.txt':
        robots = (
            f'User-agent: *\nSitemap: https://{site.canonical_host}/sitemap.xml\n'
            if site.indexing_enabled
            else 'User-agent: *\nDisallow: /\n'
        )
        return active_response(200, body=robots.encode(), mime='text/plain; charset=utf-8')
    if path in seo.redirects:
        redirect = seo.redirects[path]
        return active_response(redirect.status_code, location=redirect.location)
    if path not in pages:
        return _error(404, head=head)
    page, tags = pages[path], seo.pages[path]
    for asset_id in page.mediaIds:
        # Check manifest binding even when unrelated asset delivery is unavailable.
        image(asset_id)
    composer = (
        _compose(composers[path], contact_visible='/contact' in pages, image=image)
        if path in composers
        else ''
    )
    canonical = escape(tags.canonical_url, quote=True)
    description = escape(tags.description, quote=True)
    nav = ''.join(
        f'<li><a href="{escape(link["path"], quote=True)}">{escape(link["label"])}</a></li>'
        for link in manifest['navigation']
    )
    meta = (
        f'<meta property="og:image" content="{escape(tags.share_image_url, quote=True)}">'
        if tags.share_image_url
        else ''
    )
    shell = (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f'<title>{escape(tags.title)}</title><meta name="description" content="{description}">'
        f'<meta name="robots" content="{tags.robots}"><link rel="canonical" href="{canonical}">{meta}'
        f'</head><body><nav aria-label="Main navigation"><ul>{nav}</ul></nav>'
        f'<main><h1>{escape(page.title)}</h1>{_paragraph(page.excerpt)}'
        f'{_paragraph(page.bodyText)}{composer}</main></body></html>'
    )
    return active_response(200, body=shell.encode('utf-8'))


def read_public_release(
    *,
    site: AdmittedPublicSite,
    path: str,
    read_state: Callable[[str], ReleaseServingState],
    method: str = 'GET',
    resolve_asset: AssetResolver | None = None,
    read_asset: AssetReader | None = None,
) -> PublicReleaseResponse:
    """Serve one admitted site snapshot, with explicit no-fallback failures.

    Caller must supply the raw local request path without query and reject any
    earlier ambiguous URL decoding; HTTPS/host validation is outside this slice.
    """
    head = method == 'HEAD'
    if not isinstance(site, AdmittedPublicSite) or site.release_mode not in ('legacy', 'managed'):
        return _error(503, head=head)
    try:
        tenant = canonical_tenant_id(site.site_id)
        if tenant != site.site_id:
            return _error(503, head=head)
        state = read_state(tenant)
        if not isinstance(state, ReleaseServingState) or state.site_id != tenant:
            return _error(503, head=head)
    except (ValueError, DatabaseError):
        return _error(503, head=head)
    if state.mode == 'legacy' and state.snapshot is None and site.release_mode == 'legacy':
        return PublicReleaseResponse('legacy', None, b'', ())
    snapshot = state.snapshot
    if (
        site.release_mode != 'managed'
        or state.mode != 'active'
        or not isinstance(snapshot, ActiveSiteRelease)
        or snapshot.site_id != tenant
        or type(snapshot.generation) is not int
        or snapshot.generation <= 0
        or not isinstance(snapshot.release_id, UUID)
        or not isinstance(snapshot.manifest, ReleaseManifest)
    ):
        return _error(503, head=head)
    if method not in ('GET', 'HEAD'):
        result = _response(405)
        return PublicReleaseResponse(
            'handled', 405, result.body, (*result.headers, ('Allow', 'GET, HEAD'))
        )
    if isinstance(path, str) and path.startswith('/release-media/'):
        try:
            return _project_asset(snapshot, site, path, head, resolve_asset, read_asset)
        except (ValidationError, ValueError, OSError, DatabaseError, KeyError, TypeError):
            return _error(503, head=head)
    try:
        if path not in ('/sitemap.xml', '/robots.txt'):
            public_path(path)
    except ReleaseError:
        return _error(404, head=head)
    try:
        return _project(snapshot, site, path, head, resolve_asset)
    except (ValidationError, ValueError, OSError, DatabaseError, ImportError, KeyError, TypeError):
        return _error(503, head=head)
