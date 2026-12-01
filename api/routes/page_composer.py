"""Private draft API. Mount only within the opted-in owner workspace."""
from __future__ import annotations

import hmac
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from api.middleware.tenant import require_tenant
from api.repositories.identity_admin import require_permission
from api.repositories.page_composer import (
    ComposerConflict,
    ComposerMediaUnavailable,
    ComposerNotFound,
    PostgresPageComposerRepository,
)
from api.security.request_auth import require_authenticated_principal
from api.services.page_composer import ComposerDraftInput, StagedComposerRevision
from api.security.site_owner_pilot import is_owner_pilot_site
from api.settings import SITE_MANIFEST, settings


router = APIRouter(prefix='/content/v1/composer', tags=['page-composer'])
MAX_REQUEST = 32 * 1024
NO_STORE = {'Cache-Control': 'private, no-store'}


def _error(status: int, code: str):
    return HTTPException(status_code=status, detail=code, headers=NO_STORE)


def enabled() -> bool:
    profile_id = SITE_MANIFEST.get('siteId')
    enabled_modules = {row.get('id') for row in SITE_MANIFEST.get('modules', [])
                       if row.get('enabled') is True}
    return (
        'site-owner-composer' in enabled_modules
        or ('content-workspace' in enabled_modules
            and is_owner_pilot_site(profile_id, profile_id=profile_id))
    )


def _scope(request: Request, *, write: bool):
    if not enabled():
        raise _error(404, 'composer_not_found')
    principal = require_authenticated_principal(request)
    tenant = require_tenant(request)
    if SITE_MANIFEST.get('siteId') != tenant:
        raise _error(404, 'composer_not_found')
    try:
        require_permission(
            user_id=principal.user_id, tenant_id=tenant,
            permission='content-workspace.write',
        )
    except PermissionError as exc:
        raise _error(404, 'composer_not_found') from exc
    session_name = str(settings.SESSION_COOKIE_NAME or '')
    if write and session_name and request.cookies.get(session_name):
        cookie = request.cookies.get(str(settings.CSRF_COOKIE_NAME or ''), '').encode()
        header = request.headers.get('X-CSRF-Token', '').encode()
        if not cookie or not header or not hmac.compare_digest(cookie, header):
            raise _error(403, 'csrf_failed')
    return principal.user_id, tenant


def get_repository():
    return PostgresPageComposerRepository()


@router.get('/pages/{page_id}', response_model=StagedComposerRevision)
def page_draft(page_id: UUID, request: Request, response: Response):
    _, tenant = _scope(request, write=False)
    response.headers.update(NO_STORE)
    try:
        return get_repository().read(site_id=tenant, page_id=page_id)
    except ComposerNotFound as exc:
        raise _error(404, 'composer_not_found') from exc


def _save(request: Request, page_id: UUID, draft: ComposerDraftInput):
    actor_id, site_id = _scope(request, write=True)
    try:
        return get_repository().save(site_id=site_id, page_id=page_id, actor_id=actor_id, draft=draft)
    except ComposerNotFound as exc:
        raise _error(404, 'composer_not_found') from exc
    except ComposerConflict as exc:
        raise _error(409, 'composer_revision_conflict') from exc
    except ComposerMediaUnavailable as exc:
        raise _error(422, 'composer_media_unavailable') from exc


@router.put('/pages/{page_id}', response_model=StagedComposerRevision)
async def save_page_draft(page_id: UUID, request: Request, response: Response):
    # Reject unauthenticated or disabled callers before accepting payloads.
    await run_in_threadpool(_scope, request, write=True)
    if request.headers.get('content-type', '').split(';', 1)[0].strip().lower() != 'application/json':
        raise _error(415, 'composer_json_required')
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_REQUEST:
            raise _error(413, 'composer_layout_too_large')
        body.extend(chunk)
    try:
        draft = ComposerDraftInput.model_validate_json(body)
    except ValidationError as exc:
        # Do not echo private text fields from validation internals.
        raise _error(422, 'composer_layout_invalid') from exc
    response.headers.update(NO_STORE)
    return await run_in_threadpool(_save, request, page_id, draft)
