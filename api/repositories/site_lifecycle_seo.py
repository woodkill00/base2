"""Site-scoped draft persistence, never an active-release writer."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

from psycopg2.extras import Json

from api.db import db_conn
from api.security.identity import is_allowed
from api.services.site_lifecycle_seo import (
    ReleasePage,
    SeoDefaults,
    SeoPolicyError,
    normalize_draft_metadata,
    normalize_local_path,
    project_release_manifest_seo,
    reserved_seo_paths,
)

_TABLE = "public.sitecontent_siteseodraft"
_COLUMNS = "version, route_catalog, approved_share_image_paths, reserved_paths, metadata, redirects"
_PERM = "tenant.manage"
_VALIDATION_DEFAULTS = SeoDefaults("draft.invalid", "%s", "Draft validation only.", False)


class DraftUnavailable(Exception):
    pass


class DraftVersionConflict(Exception):
    pass


class DraftInventoryError(Exception):
    pass


@dataclass(frozen=True)
class DraftState:
    version: str
    catalog: tuple[ReleasePage, ...]
    approved_media_paths: tuple[str, ...]
    reserved_paths: tuple[str, ...]
    metadata: dict[str, dict[str, str]]
    redirects: dict[str, dict[str, str | int]]


def _catalog(value: Any) -> tuple[ReleasePage, ...]:
    if not isinstance(value, list) or not 0 < len(value) <= 5_000:
        raise DraftInventoryError()
    result: dict[str, ReleasePage] = {}
    for row in value:
        if (
            not isinstance(row, dict)
            or set(row) != {"path", "title", "public", "indexable"}
            or not isinstance(row["title"], str)
            or not 0 < len(row["title"]) <= 120
            or not row["title"].strip()
            or type(row["public"]) is not bool
            or type(row["indexable"]) is not bool
        ):
            raise DraftInventoryError()
        try:
            path = normalize_local_path(row["path"])
        except SeoPolicyError as exc:
            raise DraftInventoryError() from exc
        if path in result:
            raise DraftInventoryError()
        result[path] = ReleasePage(path, row["title"], row["public"], row["indexable"])
    if "/" not in result or not result["/"].public:
        raise DraftInventoryError()
    return tuple(result.values())


def _paths(value: Any, maximum: int) -> tuple[str, ...]:
    if not isinstance(value, list) or len(value) > maximum:
        raise DraftInventoryError()
    try:
        return tuple(dict.fromkeys(normalize_local_path(path) for path in value))
    except SeoPolicyError as exc:
        raise DraftInventoryError() from exc


def _metadata_map(
    catalog: tuple[ReleasePage, ...],
    metadata: Any,
    approved_media: tuple[str, ...],
    reserved: tuple[str, ...],
) -> dict[str, dict[str, str]]:
    if not isinstance(metadata, dict) or len(metadata) > len(catalog):
        raise SeoPolicyError("invalid_metadata")
    public_paths = frozenset(page.path for page in catalog if page.public)
    available_paths = {page.path for page in catalog}
    approved_paths = frozenset(approved_media)
    guards = reserved_seo_paths(reserved)
    checked: dict[str, dict[str, str]] = {}
    for key, values in metadata.items():
        path = normalize_local_path(key)
        if path not in available_paths or path in checked:
            raise SeoPolicyError("invalid_metadata_route")
        checked[path] = normalize_draft_metadata(
            values, public_paths=public_paths, approved_media_paths=approved_paths, reserved_paths=guards
        )
    return checked


def _redirect_map(value: Any) -> dict[str, dict[str, str | int]]:
    if not isinstance(value, dict) or len(value) > 2_000:
        raise SeoPolicyError("invalid_redirect")
    checked: dict[str, dict[str, str | int]] = {}
    for path, row in value.items():
        normalized = normalize_local_path(path)
        if normalized in checked:
            raise SeoPolicyError("redirect_source_collision")
        if (
            not isinstance(row, dict) or set(row) != {"targetPath", "statusCode"}
            or type(row["statusCode"]) is not int or row["statusCode"] not in {301, 308}
        ):
            raise SeoPolicyError("invalid_redirect")
        checked[normalized] = {
            "targetPath": normalize_local_path(row["targetPath"]), "statusCode": row["statusCode"]
        }
    return checked


def _validate(site_id: str, draft: DraftState, defaults: SeoDefaults = _VALIDATION_DEFAULTS) -> None:
    """Use the exact release validator on the publicly eligible draft preview."""
    public = {page.path for page in draft.catalog if page.public}
    project_release_manifest_seo(
        site_id=site_id,
        active_revision=draft.version,
        manifest_site_id=site_id,
        manifest_revision=draft.version,
        opted_in=True,
        defaults=defaults,
        page_inventory=draft.catalog,
        manifest_metadata={path: data for path, data in draft.metadata.items() if path in public},
        manifest_redirects=draft.redirects,
        approved_media_paths=draft.approved_media_paths,
        reserved_paths=draft.reserved_paths,
    )


def _decode(site_id: str, row: Any) -> DraftState:
    if not row:
        raise DraftUnavailable()
    version, catalog, media, reserved, metadata, redirects = row
    pages = _catalog(catalog)
    media_paths, reserved_paths = _paths(media, 5_000), _paths(reserved, 100)
    try:
        draft = DraftState(
            str(version), pages, media_paths, reserved_paths,
            _metadata_map(pages, metadata, media_paths, reserved_paths), _redirect_map(redirects),
        )
        _validate(site_id, draft)
    except SeoPolicyError as exc:
        raise DraftInventoryError() from exc
    return draft


def _response(site_id: str, state: DraftState) -> dict[str, Any]:
    return dict(
        siteId=site_id,
        version=state.version,
        pages=[
            dict(path=page.path, title=page.title, public=page.public, metadata=state.metadata.get(page.path, {}))
            for page in state.catalog
        ],
        redirects=[dict(sourcePath=source, **value) for source, value in sorted(state.redirects.items())],
        approvedShareImagePaths=list(state.approved_media_paths),
    )


def _authorize(cursor: Any, site_id: str, user_id: UUID, *, lock: bool) -> None:
    guard = " FOR SHARE OF m" if lock else ""
    cursor.execute(
        f"""
        SELECT m.role FROM public.api_identity_memberships m
        JOIN public.api_identity_organizations o ON o.id=m.organization_id
        WHERE o.tenant_id=%s AND m.user_id=%s AND m.status='active'{guard}
        """,
        (site_id, str(user_id)),
    )
    row = cursor.fetchone()
    if not row or not is_allowed(str(row[0]), _PERM):
        raise DraftUnavailable()


def _select(cursor: Any, site_id: str, *, lock: bool = False) -> DraftState:
    guard = " FOR UPDATE" if lock else ""
    cursor.execute(
        f"SELECT {_COLUMNS} FROM {_TABLE} WHERE site_id=%s AND enabled{guard}",
        (site_id,),
    )
    return _decode(site_id, cursor.fetchone())


def _change(site_id: str, old: DraftState, change: dict[str, Any]) -> DraftState:
    metadata, redirects = old.metadata.copy(), old.redirects.copy()
    op = change["type"]
    if op == "metadata":
        path = normalize_local_path(change["path"])
        if not any(page.path == path for page in old.catalog):
            raise SeoPolicyError("invalid_metadata_route")
        if change["metadata"]:
            metadata[path] = change["metadata"]
        else:
            metadata.pop(path, None)
    elif op == "upsertRedirect":
        path = normalize_local_path(change["sourcePath"])
        redirects[path] = {"targetPath": change["targetPath"], "statusCode": change["statusCode"]}
    elif op == "removeRedirect":
        path = normalize_local_path(change["sourcePath"])
        if path not in redirects:
            raise SeoPolicyError("invalid_redirect")
        del redirects[path]
    else:
        raise SeoPolicyError("invalid_change")
    draft = DraftState(
        str(uuid4()), old.catalog, old.approved_media_paths, old.reserved_paths,
        _metadata_map(old.catalog, metadata, old.approved_media_paths, old.reserved_paths),
        _redirect_map(redirects),
    )
    _validate(site_id, draft)
    return draft


class SeoDraftRepository:
    def read(self, *, site_id: str, user_id: UUID) -> dict[str, Any]:
        with (
            db_conn(tenant_id=site_id, isolation_level="REPEATABLE READ", readonly=True) as conn,
            conn.cursor() as cursor,
        ):
            _authorize(cursor, site_id, user_id, lock=False)
            return _response(site_id, _select(cursor, site_id))

    def edit(self, *, site_id: str, user_id: UUID, expected_version: UUID, change: dict[str, Any]) -> dict[str, Any]:
        with db_conn(tenant_id=site_id) as conn:
            with conn.cursor() as cursor:
                _authorize(cursor, site_id, user_id, lock=True)
                old = _select(cursor, site_id, lock=True)
                if old.version != str(expected_version):
                    raise DraftVersionConflict()
                new = _change(site_id, old, change)
                cursor.execute(
                    f"""
                    UPDATE {_TABLE}
                       SET metadata=%s, redirects=%s, version=%s, updated_at=NOW()
                     WHERE site_id=%s AND enabled AND version=%s
                    """,
                    (Json(new.metadata), Json(new.redirects), new.version, site_id, old.version),
                )
                if cursor.rowcount != 1:
                    raise DraftVersionConflict()
                cursor.execute(
                    """
                    INSERT INTO public.api_auth_audit_events (id,user_id,action,ip,user_agent,metadata_json)
                    VALUES (%s,%s,'site_seo_draft.edit','','',%s)
                    """,
                    (str(uuid4()), str(user_id), Json({"tenant_id": site_id, "action_type": change["type"]})),
                )
            conn.commit()
        return _response(site_id, new)


def capture_seo_candidate(
    *,
    cursor: Any,
    site_id: str,
    expected_version: UUID,
    page_inventory: tuple[ReleasePage, ...],
    approved_media_paths: tuple[str, ...],
    defaults: SeoDefaults,
) -> dict[str, Any]:
    """Take SEO evidence while creating an immutable M2 candidate, not activation.

    Caller must hold a tenant-bound DB transaction, independently have release
    authority, and provide the exact frozen content/media/defaults scope. This
    row lock is held until that transaction commits the immutable snapshot. Do
    not use draft rows for public reads, staging approvals, or rollbacks.
    """
    draft = _select(cursor, site_id, lock=True)
    if draft.version != str(expected_version):
        raise DraftVersionConflict()
    public = {page.path for page in page_inventory if page.public}
    candidate_metadata = {path: dict(values) for path, values in draft.metadata.items() if path in public}
    candidate = DraftState(
        draft.version, page_inventory, approved_media_paths, draft.reserved_paths,
        candidate_metadata, {path: dict(values) for path, values in draft.redirects.items()},
    )
    _validate(site_id, candidate, defaults)
    return {"seoDraftVersion": draft.version, "metadata": candidate.metadata, "redirects": candidate.redirects}
