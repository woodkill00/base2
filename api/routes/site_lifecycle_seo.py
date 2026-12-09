"""Authorized owner-only SEO draft transport; unmounted until root integrates it."""

from __future__ import annotations

import hmac
from typing import Annotated, Literal, NoReturn
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from psycopg2 import Error as PostgresError
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.concurrency import run_in_threadpool

from api.middleware.tenant import require_tenant
from api.repositories.site_lifecycle_seo import DraftInventoryError, DraftUnavailable, DraftVersionConflict, SeoDraftRepository
from api.security.request_auth import require_authenticated_user
from api.services.site_lifecycle_seo import SeoPolicyError
from api.settings import settings

router = APIRouter(prefix="/owner/v1/sites", tags=["owner-site-seo"])
_MAX_CHANGE_BODY = 8_192


class ClosedModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PageMetadata(ClosedModel):
    title: str | None = Field(default=None, max_length=180)
    description: str | None = Field(default=None, max_length=320)
    canonicalPath: str | None = Field(default=None, max_length=256)
    shareImagePath: str | None = Field(default=None, max_length=256)


class MetadataChange(ClosedModel):
    type: Literal["metadata"]
    path: str = Field(min_length=1, max_length=256)
    metadata: PageMetadata


class UpsertRedirect(ClosedModel):
    type: Literal["upsertRedirect"]
    sourcePath: str = Field(min_length=1, max_length=256)
    targetPath: str = Field(min_length=1, max_length=256)
    statusCode: Literal[301, 308]


class RemoveRedirect(ClosedModel):
    type: Literal["removeRedirect"]
    sourcePath: str = Field(min_length=1, max_length=256)


class DraftMutation(ClosedModel):
    siteId: str = Field(min_length=3, max_length=63, pattern="^[a-z][a-z0-9-]{2,62}$")
    expectedVersion: UUID
    change: Annotated[MetadataChange | UpsertRedirect | RemoveRedirect, Field(discriminator="type")]


class DraftPage(ClosedModel):
    path: str
    title: str
    public: bool
    metadata: PageMetadata


class DraftRedirect(ClosedModel):
    sourcePath: str
    targetPath: str
    statusCode: Literal[301, 308]


class DraftResponse(ClosedModel):
    siteId: str
    version: UUID
    pages: list[DraftPage]
    redirects: list[DraftRedirect]
    approvedShareImagePaths: list[str]


def get_repository() -> SeoDraftRepository:
    return SeoDraftRepository()


Repository = Annotated[SeoDraftRepository, Depends(get_repository)]


def _authenticate(request: Request, site_id: str) -> UUID:
    user = require_authenticated_user(request)
    if require_tenant(request) != site_id:
        raise HTTPException(status_code=404, detail="seo_draft_not_found")
    return user


def _check_cookie_csrf(request: Request) -> None:
    name = str(settings.SESSION_COOKIE_NAME or "")
    if name and request.cookies.get(name):
        cookie = request.cookies.get(str(settings.CSRF_COOKIE_NAME or ""), "")
        supplied = request.headers.get("x-csrf-token", "")
        if not cookie or not supplied or not hmac.compare_digest(cookie.encode(), supplied.encode()):
            raise HTTPException(status_code=403, detail="csrf_failed")


def _map_error(exc: Exception) -> NoReturn:
    if isinstance(exc, DraftUnavailable):
        raise HTTPException(status_code=404, detail="seo_draft_not_found") from exc
    if isinstance(exc, DraftVersionConflict):
        raise HTTPException(status_code=409, detail="seo_draft_version_conflict") from exc
    if isinstance(exc, SeoPolicyError):
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    raise HTTPException(status_code=503, detail="seo_draft_unavailable") from exc


@router.get("/{site_id}/seo-draft", response_model=DraftResponse, response_model_exclude_none=True)
def read_seo_draft(site_id: str, request: Request, response: Response, repository: Repository):
    user = _authenticate(request, site_id)
    response.headers["Cache-Control"] = "private, no-store"
    try:
        return repository.read(site_id=site_id, user_id=user)
    except (DraftInventoryError, DraftUnavailable, PostgresError, RuntimeError) as exc:
        _map_error(exc)


async def _read_mutation(request: Request) -> DraftMutation:
    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json":
        raise HTTPException(status_code=415, detail="seo_draft_json_required")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > _MAX_CHANGE_BODY:
            raise HTTPException(status_code=413, detail="seo_draft_request_too_large")
        body.extend(chunk)
    try:
        return DraftMutation.model_validate_json(body)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail="seo_draft_request_invalid") from exc


@router.patch("/{site_id}/seo-draft", response_model=DraftResponse, response_model_exclude_none=True)
async def edit_seo_draft(site_id: str, request: Request, response: Response, repository: Repository):
    user = _authenticate(request, site_id)
    _check_cookie_csrf(request)
    mutation = await _read_mutation(request)
    if mutation.siteId != site_id:
        raise HTTPException(status_code=404, detail="seo_draft_not_found")
    response.headers["Cache-Control"] = "private, no-store"
    try:
        return await run_in_threadpool(
            repository.edit, site_id=site_id, user_id=user, expected_version=mutation.expectedVersion,
            change=mutation.change.model_dump(exclude_none=True),
        )
    except (DraftInventoryError, DraftUnavailable, DraftVersionConflict, SeoPolicyError, PostgresError, RuntimeError) as exc:
        _map_error(exc)
