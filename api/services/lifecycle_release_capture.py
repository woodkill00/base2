"""Trusted, version-bound inputs to site release review; not request schemas."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from api.security.tenant_context import canonical_tenant_id
from api.services.lifecycle_release import ReleaseError, ReleaseManifest, digest, public_path

_UNAVAILABLE = 'site_release_source_unavailable'
_STALE = 'site_release_source_stale'


@dataclass(frozen=True)
class PageReference:
    path: str
    record_id: UUID
    revision: int


@dataclass(frozen=True)
class MediaReference:
    asset_id: UUID
    object_version: int
    sha256: str


@dataclass(frozen=True)
class ComposerReference:
    path: str
    page_id: UUID
    revision: int


@dataclass(frozen=True)
class PublicComposerRevision:
    site_id: str
    reference: ComposerReference
    # Must come from the current site-bound, approved staging adapter.
    staged: object


@dataclass(frozen=True)
class CaptureSelection:
    """Expected current revisions from trusted selection; never an arbitrary request body."""

    site_id: str
    site_revision: str
    seo_revision: str
    pages: tuple[PageReference, ...]
    media: tuple[MediaReference, ...]
    composer: tuple[ComposerReference, ...] = ()


@dataclass(frozen=True)
class NavigationLink:
    label: str
    path: str


@dataclass(frozen=True)
class PublicPageRevision:
    site_id: str
    reference: PageReference
    state: str
    deleted: bool
    title: str
    excerpt: str
    body_text: str
    media_ids: tuple[UUID, ...] = ()


@dataclass(frozen=True)
class PublicMediaRevision:
    site_id: str
    reference: MediaReference
    status: str
    visibility: str
    removed: bool


@dataclass(frozen=True)
class SeoPage:
    path: str
    title: str
    description: str
    canonical_path: str
    indexable: bool
    share_media_id: UUID | None = None


@dataclass(frozen=True)
class PublicRedirect:
    source_path: str
    target_path: str
    status_code: int


@dataclass(frozen=True)
class PublishedSiteSource:
    """A transaction-pinned site authoring adapter result; no raw metadata or storage keys."""

    site_id: str
    site_revision: str
    seo_revision: str
    pages: tuple[PublicPageRevision, ...]
    navigation: tuple[NavigationLink, ...]
    seo: tuple[SeoPage, ...]
    redirects: tuple[PublicRedirect, ...]
    media: tuple[PublicMediaRevision, ...]
    composer: tuple[PublicComposerRevision, ...] = ()


def _valid_revision(value: object) -> bool:
    return type(value) is int and 0 < value < 2**31


def _text(value: object, limit: int, *, required: bool = False) -> str:
    if (
        not isinstance(value, str)
        or len(value) > limit
        or (required and not value.strip())
        or '\0' in value
    ):
        raise ReleaseError(_UNAVAILABLE)
    return value


def _map(items, item_type, key):
    if not isinstance(items, tuple) or len(items) > 200:
        raise ReleaseError(_UNAVAILABLE)
    result = {}
    for item in items:
        if not isinstance(item, item_type):
            raise ReleaseError(_UNAVAILABLE)
        component = key(item)
        if component in result:
            raise ReleaseError(_UNAVAILABLE)
        result[component] = item
    return result


def _uuid(value: object) -> UUID:
    if not isinstance(value, UUID):
        raise ReleaseError(_UNAVAILABLE)
    return value


def _page_path(reference: PageReference) -> str:
    if (
        not isinstance(reference, PageReference)
        or not _valid_revision(reference.revision)
        or not isinstance(reference.record_id, UUID)
    ):
        raise ReleaseError(_UNAVAILABLE)
    return public_path(reference.path)


def _media_asset(reference: MediaReference) -> UUID:
    if not isinstance(reference, MediaReference) or not _valid_revision(reference.object_version):
        raise ReleaseError(_UNAVAILABLE)
    digest(reference.sha256)
    return _uuid(reference.asset_id)


def _composer_path(reference: ComposerReference) -> str:
    if (
        not isinstance(reference, ComposerReference)
        or not _valid_revision(reference.revision)
        or not isinstance(reference.page_id, UUID)
    ):
        raise ReleaseError(_UNAVAILABLE)
    return public_path(reference.path)


def _capture_composer(site, selection, source, selected_pages, pages, used_media):
    expected = _map(selection.composer, ComposerReference, _composer_path)
    supplied = _map(
        source.composer, PublicComposerRevision, lambda item: _composer_path(item.reference)
    )
    if expected.keys() != supplied.keys() or not supplied.keys() <= pages.keys():
        raise ReleaseError(_STALE)
    if not supplied:
        return
    from api.services.page_composer import StagedComposerRevision

    for path, item in supplied.items():
        if item.site_id != site or not isinstance(item.staged, StagedComposerRevision):
            raise ReleaseError(_UNAVAILABLE)
        # An exact draft revision belongs to the canonical page at this path,
        # not just any selected draft from the same site.
        if (
            item.reference != expected[path]
            or item.reference.page_id != selected_pages[path].record_id
            or (item.staged.pageId, item.staged.revision)
            != (item.reference.page_id, item.reference.revision)
        ):
            raise ReleaseError(_STALE)
        # Reparse a serialized projection: a mutated nested model is not trusted.
        try:
            staged = StagedComposerRevision.model_validate(item.staged.model_dump(mode='json'))
        except ValueError:
            raise ReleaseError(_UNAVAILABLE) from None
        used_media.update(staged.layout.media_ids())
        pages[path]['composer'] = staged.model_dump(mode='json')


def build_captured_manifest(
    *, site_id: str, selection: CaptureSelection, source: PublishedSiteSource
) -> ReleaseManifest:
    """Validate all selected revisions and allowlist every captured public field."""
    site = canonical_tenant_id(site_id)
    if (
        not isinstance(selection, CaptureSelection)
        or not isinstance(source, PublishedSiteSource)
        or selection.site_id != site
        or source.site_id != site
    ):
        raise ReleaseError(_UNAVAILABLE)
    for version in (
        selection.site_revision,
        selection.seo_revision,
        source.site_revision,
        source.seo_revision,
    ):
        digest(version)
    if (selection.site_revision, selection.seo_revision) != (
        source.site_revision,
        source.seo_revision,
    ):
        raise ReleaseError(_STALE)
    expected_pages = _map(selection.pages, PageReference, _page_path)
    expected_media = _map(selection.media, MediaReference, _media_asset)
    actual_pages = _map(source.pages, PublicPageRevision, lambda x: _page_path(x.reference))
    actual_media = _map(source.media, PublicMediaRevision, lambda x: _media_asset(x.reference))
    if actual_pages.keys() != expected_pages.keys() or actual_media.keys() != expected_media.keys():
        raise ReleaseError(_STALE)
    used_media = set()
    pages = {}
    for path, item in actual_pages.items():
        if item.site_id != site or item.state != 'published' or item.deleted is not False:
            raise ReleaseError(_UNAVAILABLE)
        if item.reference != expected_pages[path]:
            raise ReleaseError(_STALE)
        if not isinstance(item.media_ids, tuple) or len(item.media_ids) > 64:
            raise ReleaseError(_UNAVAILABLE)
        page_media = [_uuid(asset) for asset in item.media_ids]
        if len(page_media) != len(set(page_media)):
            raise ReleaseError(_UNAVAILABLE)
        used_media.update(page_media)
        pages[path] = {
            'title': _text(item.title, 240, required=True),
            'excerpt': _text(item.excerpt, 2000),
            'bodyText': _text(item.body_text, 16000),
            'mediaIds': [str(asset) for asset in page_media],
        }
    _capture_composer(site, selection, source, expected_pages, pages, used_media)
    metadata = {}
    for path, item in _map(source.seo, SeoPage, lambda x: public_path(x.path)).items():
        canonical_path = public_path(item.canonical_path)
        if path not in pages or canonical_path not in pages or type(item.indexable) is not bool:
            raise ReleaseError(_UNAVAILABLE)
        meta = {
            'title': _text(item.title, 240, required=True),
            'description': _text(item.description, 500),
            'canonicalPath': canonical_path,
            'indexable': item.indexable,
        }
        if item.share_media_id is not None:
            used_media.add(_uuid(item.share_media_id))
            meta['shareMediaId'] = str(item.share_media_id)
        metadata[path] = meta
    if used_media != set(actual_media):
        raise ReleaseError(_STALE)
    media = {}
    for asset_id, item in actual_media.items():
        if (
            item.site_id != site
            or item.visibility != 'public'
            or item.removed is not False
            or item.status not in ('ready', 'validated')
        ):
            raise ReleaseError(_UNAVAILABLE)
        if item.reference != expected_media[asset_id]:
            raise ReleaseError(_STALE)
        media[str(asset_id)] = digest(item.reference.sha256)
    if not isinstance(source.navigation, tuple) or len(source.navigation) > 200:
        raise ReleaseError(_UNAVAILABLE)
    navigation = []
    for link in source.navigation:
        if not isinstance(link, NavigationLink):
            raise ReleaseError(_UNAVAILABLE)
        navigation.append(
            {'label': _text(link.label, 120, required=True), 'path': public_path(link.path)}
        )
    redirects = {
        path: {'targetPath': public_path(item.target_path), 'statusCode': item.status_code}
        for path, item in _map(
            source.redirects, PublicRedirect, lambda x: public_path(x.source_path)
        ).items()
    }
    # Reject the same reserved paths and invalid canonical graph at capture
    # rather than persisting a candidate that the public projection cannot serve.
    from api.services.site_lifecycle_seo import (
        ReleasePage,
        ReviewedRedirect,
        SeoOverride,
        SeoPolicyError,
        validate_public_seo_routes,
    )

    try:
        _, canonical_paths, _ = validate_public_seo_routes(
            pages=tuple(
                ReleasePage(
                    path,
                    page['title'],
                    True,
                    metadata.get(path, {}).get('indexable', False),
                    SeoOverride(canonical_path=metadata.get(path, {}).get('canonicalPath')),
                )
                for path, page in pages.items()
            ),
            redirects=tuple(
                ReviewedRedirect(path, route['targetPath'], route['statusCode'])
                for path, route in redirects.items()
            ),
        )
    except SeoPolicyError:
        raise ReleaseError(_UNAVAILABLE) from None
    if canonical_paths.keys() != pages.keys():
        raise ReleaseError(_UNAVAILABLE)
    revisions = {
        'site': source.site_revision,
        'seo': source.seo_revision,
        'pages': {
            path: {'recordId': str(item.reference.record_id), 'revision': item.reference.revision}
            for path, item in actual_pages.items()
        },
        'media': {str(key): item.reference.object_version for key, item in actual_media.items()},
    }
    return ReleaseManifest(
        {
            'schemaVersion': 1,
            'pages': pages,
            'navigation': navigation,
            'metadata': metadata,
            'redirects': redirects,
            'media': media,
            'sourceRevisions': revisions,
        }
    )


# These names describe M2's trusted evidence inputs. They do not change or
# replace any existing CI, scanner, or release policy.
RELEASE_CHECKS = frozenset(
    {
        'source-revisions',
        'public-projection',
        'media-integrity',
        'link-and-route-integrity',
        'native-release-gates',
    }
)


@dataclass(frozen=True)
class VerifiedReleaseReport:
    """Output of the server-held verifier after verifying artifact provenance.

    This type is not itself a signature or proof. Never populate it from a
    request, a raw local JSON body, or an unverified CI artifact.
    """

    site_id: str
    release_id: UUID
    manifest_digest: str
    artifact_digest: str
    completed_at: datetime
    checks: tuple[tuple[str, str], ...]


def verified_health(
    report: object, *, site_id: str, release_id: UUID, manifest_digest: str, artifact_digest: str
) -> bool:
    if (
        not isinstance(report, VerifiedReleaseReport)
        or (report.site_id, report.release_id, report.manifest_digest, report.artifact_digest)
        != (site_id, release_id, manifest_digest, artifact_digest)
        or not isinstance(report.completed_at, datetime)
        or report.completed_at.utcoffset() is None
        or not isinstance(report.checks, tuple)
        or len(report.checks) != len(RELEASE_CHECKS)
    ):
        raise ReleaseError('site_release_evidence_invalid')
    outcomes = {}
    for item in report.checks:
        if not isinstance(item, tuple) or len(item) != 2:
            raise ReleaseError('site_release_evidence_invalid')
        check, outcome = item
        if not isinstance(check, str) or check in outcomes or outcome not in ('passed', 'failed'):
            raise ReleaseError('site_release_evidence_invalid')
        outcomes[check] = outcome
    if outcomes.keys() != RELEASE_CHECKS:
        raise ReleaseError('site_release_evidence_invalid')
    return all(outcome == 'passed' for outcome in outcomes.values())
