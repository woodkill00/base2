"""Tenant-scoped, append-only page layout revisions."""
from __future__ import annotations

import json
from uuid import UUID, uuid4

from api.db import workspace_db_conn
from api.repositories.content_workspace import _audit
from api.services.page_composer import ComposerDraftInput, ComposerLayout, StagedComposerRevision


class ComposerNotFound(Exception):
    pass


class ComposerConflict(Exception):
    pass


class ComposerMediaUnavailable(Exception):
    pass


def _page(cur, *, site_id: str, page_id: UUID):
    cur.execute(
        """SELECT 1 FROM sitecontent_contentrecord WHERE site_id=%s AND id=%s
        AND deleted_at IS NULL AND state NOT IN ('archived','deleted')""",
        (site_id, str(page_id)),
    )
    if not cur.fetchone():
        raise ComposerNotFound


def _latest(cur, *, site_id: str, page_id: UUID):
    cur.execute(
        """SELECT revision, layout FROM sitecontent_pagecomposerrevision
        WHERE site_id=%s AND page_id=%s ORDER BY revision DESC LIMIT 1""",
        (site_id, str(page_id)),
    )
    return cur.fetchone()


def _verify_media(cur, *, site_id: str, layout: ComposerLayout):
    for asset_id in layout.media_ids():
        cur.execute(
            """SELECT 1 FROM sitecontent_mediaasset WHERE site_id=%s AND id=%s
            AND status IN ('validated','ready') AND visibility='public'
            AND media_type IN ('image/jpeg','image/png','image/webp','image/avif')
            AND deleted_at IS NULL AND archived_at IS NULL""",
            (site_id, str(asset_id)),
        )
        if not cur.fetchone():
            raise ComposerMediaUnavailable


def _revision(page_id, row):
    revision, layout = row or (0, {'schemaVersion': 1, 'blocks': []})
    return StagedComposerRevision(pageId=page_id, revision=revision, layout=layout)


class PostgresPageComposerRepository:
    def read(self, *, site_id: str, page_id: UUID) -> StagedComposerRevision:
        with workspace_db_conn(tenant_id=site_id) as conn, conn.cursor() as cur:
            _page(cur, site_id=site_id, page_id=page_id)
            return _revision(page_id, _latest(cur, site_id=site_id, page_id=page_id))

    def save(self, *, site_id: str, page_id: UUID, actor_id: UUID, draft: ComposerDraftInput):
        with workspace_db_conn(tenant_id=site_id) as conn, conn, conn.cursor() as cur:
            _page(cur, site_id=site_id, page_id=page_id)
            previous = _latest(cur, site_id=site_id, page_id=page_id)
            revision = previous[0] if previous else 0
            if revision != draft.expectedRevision or revision >= 2147483646:
                raise ComposerConflict
            _verify_media(cur, site_id=site_id, layout=draft.layout)
            cur.execute(
                """INSERT INTO sitecontent_pagecomposerrevision
                (id,site_id,page_id,revision,layout,created_at)
                VALUES (%s,%s,%s,%s,%s::jsonb,NOW())
                ON CONFLICT (site_id,page_id,revision) DO NOTHING
                RETURNING revision,layout""",
                (str(uuid4()), site_id, str(page_id), revision + 1, json.dumps(draft.layout.model_dump(mode='json'))),
            )
            row = cur.fetchone()
            if not row:
                raise ComposerConflict
            _audit(
                cur, site_id=site_id, actor_ref=str(actor_id), object_type='page_layout',
                object_ref=str(page_id), action='composer_draft_save',
            )
            return _revision(page_id, row)

    def stage(self, *, site_id: str, page_id: UUID, revision: int) -> StagedComposerRevision:
        """Read the requested immutable draft and revalidate media before release review."""
        with workspace_db_conn(tenant_id=site_id) as conn, conn.cursor() as cur:
            _page(cur, site_id=site_id, page_id=page_id)
            cur.execute(
                """SELECT revision, layout FROM sitecontent_pagecomposerrevision
                WHERE site_id=%s AND page_id=%s AND revision=%s""",
                (site_id, str(page_id), revision),
            )
            row = cur.fetchone()
            if not row:
                raise ComposerNotFound
            candidate = _revision(page_id, row)
            _verify_media(cur, site_id=site_id, layout=candidate.layout)
            return candidate
