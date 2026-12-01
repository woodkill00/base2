"""Bridge trusted M2 source reads to immutable M5 draft evidence."""

from __future__ import annotations

import hashlib
from dataclasses import replace
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

from api.repositories.site_lifecycle_seo import DraftInventoryError, DraftUnavailable, DraftVersionConflict, capture_seo_candidate
from api.services.lifecycle_release import ReleaseError, public_path
from api.services.lifecycle_release_capture import CaptureSelection, PublicPageRevision, PublicRedirect, PublishedSiteSource, SeoPage
from api.services.site_lifecycle_seo import SeoPolicyError, project_release_manifest_seo
from api.services.site_seo_profile_inventory import ProfileSeoInventory

_SOURCE_ERROR = "site_release_source_unavailable"
_STALE_ERROR = "site_release_source_stale"


def seo_revision_digest(*, site_id: str, version: UUID) -> str:
    """Bind opaque draft revision to the exact site for M2's sourceRevisions."""
    if not isinstance(version, UUID):
        raise ReleaseError(_SOURCE_ERROR)
    return hashlib.sha256(f"base2-seo-v1:{site_id}:{version}".encode()).hexdigest()


def capture_profile_seo(
    *,
    cursor: Any,
    selection: CaptureSelection,
    source: PublishedSiteSource,
    inventory: ProfileSeoInventory,
    expected_seo_version: UUID,
) -> PublishedSiteSource:
    """Add SEO to trusted content/media inputs using M2's cursor and transaction.

    Call only after reading exact approved page/media revisions from real
    repositories. This function cannot attest those reads or activate a release.
    """
    if (
        not isinstance(selection, CaptureSelection)
        or not isinstance(source, PublishedSiteSource)
        or not isinstance(inventory, ProfileSeoInventory)
        or not selection.site_id == source.site_id == inventory.site_id
        or not isinstance(source.pages, tuple) or len(source.pages) > 200
        or source.seo or source.redirects
    ):
        raise ReleaseError(_SOURCE_ERROR)
    if inventory.approved_share_paths:
        # No byte delivery attestation exists for a social crawler. Do not
        # turn asset metadata or a private grant URL into a public image.
        raise ReleaseError(_SOURCE_ERROR)
    site = inventory.site_id
    expected_hash = seo_revision_digest(site_id=site, version=expected_seo_version)
    if (
        selection.seo_revision != expected_hash
        or source.seo_revision != expected_hash
        or source.site_revision != selection.site_revision
        or source.site_revision != inventory.profile_digest
    ):
        raise ReleaseError(_STALE_ERROR)
    actual = {}
    for row in source.pages:
        if not isinstance(row, PublicPageRevision):
            raise ReleaseError(_SOURCE_ERROR)
        path = public_path(row.reference.path)
        if (
            path in actual or row.site_id != site or row.state != "published" or row.deleted is not False
        ):
            raise ReleaseError(_SOURCE_ERROR)
        actual[path] = row
    routes = {page.path: page for page in inventory.routes}
    if "/" not in actual or any(path not in routes or not routes[path].public for path in actual):
        raise ReleaseError(_SOURCE_ERROR)
    pages = tuple(
        replace(page, title=actual[page.path].title, public=True)
        if page.path in actual else replace(page, public=False)
        for page in inventory.routes
    )
    try:
        frozen = capture_seo_candidate(
            cursor=cursor, site_id=site, expected_version=expected_seo_version, page_inventory=pages,
            approved_media_paths=(), defaults=inventory.defaults,
        )
        projection = project_release_manifest_seo(
            site_id=site, active_revision=expected_hash, manifest_site_id=site, manifest_revision=expected_hash,
            opted_in=True, defaults=inventory.defaults, page_inventory=pages,
            manifest_metadata=frozen["metadata"], manifest_redirects=frozen["redirects"],
            approved_media_paths=(), reserved_paths=inventory.reserved_paths,
        )
    except DraftVersionConflict as exc:
        raise ReleaseError(_STALE_ERROR) from exc
    except (DraftInventoryError, DraftUnavailable, SeoPolicyError) as exc:
        raise ReleaseError(_SOURCE_ERROR) from exc
    if projection is None or projection.pages.keys() != actual.keys():
        raise ReleaseError(_SOURCE_ERROR)
    return replace(
        source,
        seo=tuple(
            SeoPage(
                path, meta.title, meta.description, urlsplit(meta.canonical_url).path,
                meta.robots == "index,follow",
            )
            for path, meta in projection.pages.items()
        ),
        redirects=tuple(
            PublicRedirect(path, entry.location, entry.status_code)
            for path, entry in projection.redirects.items()
        ),
    )
