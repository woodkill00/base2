"""Unmounted text-only materialization from one exact published-row snapshot."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from api.security.tenant_context import canonical_tenant_id
from api.services.lifecycle_release import ReleaseError, digest, public_path
from api.services.lifecycle_release_capture import (
    CaptureSelection,
    NavigationLink,
    PageReference,
    PublicPageRevision,
    PublicRedirect,
    PublishedSiteSource,
    SeoPage,
)

_UNAVAILABLE = 'site_release_source_unavailable'
_STALE = 'site_release_source_stale'
_MAX_ITEMS = 200


@dataclass(frozen=True)
class PublishedTextCatalog:
    """Immutable operator-owned route/profile/SEO input from outside the browser.

    This first adapter deliberately rejects media/composer authoring and does
    not choose a profile or discover a route from submitted data. The caller
    remains responsible for independently attesting catalog provenance.
    """

    site_id: str
    site_revision: str
    seo_revision: str
    routes: tuple[tuple[str, UUID], ...]
    navigation: tuple[NavigationLink, ...] = ()
    seo: tuple[SeoPage, ...] = ()
    redirects: tuple[PublicRedirect, ...] = ()

    def __call__(self, cursor, site_id: str, selection: CaptureSelection) -> PublishedSiteSource:
        site = canonical_tenant_id(site_id)
        if (
            site != site_id
            or self.site_id != site
            or not isinstance(selection, CaptureSelection)
            or selection.site_id != site
            or selection.media != ()
            or selection.composer != ()
            or not isinstance(self.routes, tuple)
            or not 0 < len(self.routes) <= _MAX_ITEMS
            or not isinstance(selection.pages, tuple)
            or len(selection.pages) != len(self.routes)
        ):
            raise ReleaseError(_UNAVAILABLE)
        if (digest(self.site_revision), digest(self.seo_revision)) != (
            selection.site_revision, selection.seo_revision
        ):
            raise ReleaseError(_STALE)
        routes: dict[str, UUID] = {}
        for entry in self.routes:
            if (
                not isinstance(entry, tuple)
                or len(entry) != 2
                or not isinstance(entry[1], UUID)
                or public_path(entry[0]) in routes
            ):
                raise ReleaseError(_UNAVAILABLE)
            routes[entry[0]] = entry[1]
        if '/' not in routes or len(set(routes.values())) != len(routes):
            raise ReleaseError(_UNAVAILABLE)
        expected = {}
        for item in selection.pages:
            if (
                not isinstance(item, PageReference)
                or public_path(item.path) not in routes
                or routes[item.path] != item.record_id
                or item.record_id in expected
                or type(item.revision) is not int
                or not 0 < item.revision < 2**31
            ):
                raise ReleaseError(_STALE)
            expected[item.record_id] = item
        # One read on the caller's already tenant-scoped transaction cursor,
        # one PostgreSQL statement snapshot. No writes or secondary sessions.
        # Bound database result sizes before transfer; never select raw metadata.
        cursor.execute(
            """SELECT id::text, site_id, version, title, excerpt, body
               FROM public.sitecontent_contentrecord
               WHERE site_id=%s AND id = ANY(%s::uuid[])
                 AND state='published' AND deleted_at IS NULL
                 AND (publish_at IS NULL OR publish_at<=statement_timestamp())
                 AND char_length(title) BETWEEN 1 AND 240
                 AND char_length(excerpt)<=2000 AND char_length(body)<=16000
               ORDER BY id""",
            (site, [str(record_id) for record_id in sorted(expected)]),
        )
        found: dict[UUID, PublicPageRevision] = {}
        for stored_id, owner, version, title, excerpt, body in cursor.fetchall():
            try:
                record_id = UUID(stored_id)
            except (TypeError, ValueError):
                raise ReleaseError(_UNAVAILABLE) from None
            ref = expected.get(record_id)
            if owner != site or record_id in found:
                raise ReleaseError(_UNAVAILABLE)
            if ref is None or type(version) is not int or version != ref.revision:
                raise ReleaseError(_STALE)
            found[record_id] = PublicPageRevision(site, ref, 'published', False, title, excerpt, body)
        if found.keys() != expected.keys():
            raise ReleaseError(_STALE)
        return PublishedSiteSource(
            site, self.site_revision, self.seo_revision,
            tuple(found[item.record_id] for item in selection.pages),
            self.navigation, self.seo, self.redirects, (),
        )
