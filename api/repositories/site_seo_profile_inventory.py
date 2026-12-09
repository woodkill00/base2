"""Apply a server-owned SEO inventory from an explicit local operator session."""

from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

from psycopg2.extras import Json

from api.repositories.site_lifecycle_seo import DraftState, DraftVersionConflict, _authorize, _metadata_map, _redirect_map, _validate
from api.services.site_seo_profile_inventory import ProfileSeoInventory, StoredPage, compose_profile_inventory

_TABLE = "public.sitecontent_siteseodraft"


def read_profile_inventory(
    *, cursor: Any, site_id: str, profile: dict[str, Any], profile_digest: str
) -> ProfileSeoInventory:
    """Use the operator's transaction holding the exact site's scope."""
    cursor.execute(
        """
        SELECT content_type,slug,title,state,sitemap_include
        FROM public.sitecontent_contentrecord
        WHERE site_id=%s AND deleted_at IS NULL AND state IN ('published','draft','in_review','scheduled')
          AND ((content_type='page' AND slug IN ('about','privacy','terms','accessibility'))
               OR content_type IN ('blog-post','doc-page','gallery-item','portfolio-item'))
        ORDER BY content_type,slug,id
        LIMIT 191 FOR SHARE
        """,
        (site_id,),
    )
    return compose_profile_inventory(
        site_id=site_id, profile=profile, profile_digest=profile_digest,
        stored_pages=tuple(StoredPage(*row) for row in cursor.fetchall()),
    )


def provision_profile_inventory(
    *,
    cursor: Any,
    site_id: str,
    actor: UUID,
    profile: dict[str, Any],
    profile_digest: str,
    expected_version: UUID | None,
) -> str:
    """Create or refresh a single site draft; commits are the local caller's responsibility."""
    _authorize(cursor, site_id, actor, lock=True)
    inventory = read_profile_inventory(
        cursor=cursor, site_id=site_id, profile=profile, profile_digest=profile_digest
    )
    cursor.execute(f"SELECT version,metadata,redirects FROM {_TABLE} WHERE site_id=%s FOR UPDATE", (site_id,))
    previous = cursor.fetchone()
    if (previous is None) != (expected_version is None) or (previous and str(previous[0]) != str(expected_version)):
        raise DraftVersionConflict()
    raw_metadata, raw_redirects = previous[1:] if previous else ({}, {})
    proposed = DraftState(
        str(uuid4()), inventory.routes, inventory.approved_share_paths, inventory.reserved_paths,
        _metadata_map(inventory.routes, raw_metadata, inventory.approved_share_paths, inventory.reserved_paths),
        _redirect_map(raw_redirects),
    )
    # Existing invalidated edits must be explicitly reconciled by an operator
    # before making this draft available under a different inventory.
    _validate(site_id, proposed, inventory.defaults)
    catalog = [
        dict(path=page.path, title=page.title, public=page.public, indexable=page.indexable)
        for page in proposed.catalog
    ]
    values = (proposed.version, Json(catalog), Json(proposed.approved_media_paths), Json(proposed.reserved_paths))
    if previous:
        cursor.execute(
            f"""
            UPDATE {_TABLE} SET version=%s, route_catalog=%s, approved_share_image_paths=%s,
                reserved_paths=%s, enabled=TRUE, updated_at=NOW()
            WHERE site_id=%s AND version=%s
            """, (*values, site_id, str(expected_version)),
        )
    else:
        cursor.execute(
            f"""
            INSERT INTO {_TABLE} (site_id,enabled,version,route_catalog,approved_share_image_paths,
                reserved_paths,metadata,redirects,created_at,updated_at)
            VALUES (%s,TRUE,%s,%s,%s,%s,'{{}}','{{}}',NOW(),NOW()) ON CONFLICT DO NOTHING
            """, (site_id, *values),
        )
    if cursor.rowcount != 1:
        raise DraftVersionConflict()
    cursor.execute(
        """
        INSERT INTO public.api_auth_audit_events (id,user_id,action,ip,user_agent,metadata_json)
        VALUES (%s,%s,'site_seo_draft.provision','','',%s)
        """,
        (str(uuid4()), str(actor), Json({"tenant_id": site_id, "profile_digest": inventory.profile_digest})),
    )
    return proposed.version
