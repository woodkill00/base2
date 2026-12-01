"""Opt-in, private intake triage. This route never sends or exposes intake secrets."""

from __future__ import annotations

import hmac
import os
import unicodedata
from datetime import datetime
from typing import Annotated, Any, Literal, NoReturn
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from psycopg2 import Error as DatabaseError
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from api.middleware.tenant import require_tenant
from api.repositories.lead_inbox import PostgresLeadInboxRepository
from api.security.content_workspace import CursorCodec, CursorError
from api.security.request_auth import require_authenticated_principal
from api.security.tenant_context import TENANT_ID_PATTERN
from api.settings import SITE_MANIFEST, settings

router = APIRouter(prefix='/leads/v1', tags=['lead-inbox'])
LeadStatus = Literal['new', 'in_progress', 'handled']
PATCH_LIMIT = 16_384


class LeadSummary(BaseModel):
    submissionId: UUID
    formKey: str
    receivedAt: datetime
    status: LeadStatus
    revision: int
    assigneeId: UUID | None


class LeadAssignee(BaseModel):
    id: UUID
    displayName: str


class LeadAssigneePage(BaseModel):
    items: list[LeadAssignee]


class LeadNote(BaseModel):
    id: int
    body: str
    createdAt: datetime
    authorId: UUID


class LeadDetail(LeadSummary):
    fields: dict[str, Any]
    notes: list[LeadNote]


class LeadPage(BaseModel):
    items: list[LeadSummary]
    nextCursor: str | None


class PatchLead(BaseModel):
    model_config = ConfigDict(extra='forbid')
    expectedRevision: int = Field(ge=1, le=2_147_483_646, strict=True)
    status: LeadStatus | None = None
    assignment: Literal['keep', 'clear', 'set'] = 'keep'
    assigneeId: UUID | None = None
    note: str | None = Field(default=None, max_length=2000)

    @field_validator('note')
    @classmethod
    def validate_note(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not value.strip() or any(
            unicodedata.category(c) in {'Cc', 'Cs'} and c not in '\n\t' for c in value
        ):
            raise ValueError('invalid_note')
        return value.strip()

    @model_validator(mode='after')
    def validate_action(self):
        if (self.assignment == 'set') != (self.assigneeId is not None):
            raise ValueError('invalid_assignment')
        if self.status is None and self.assignment == 'keep' and self.note is None:
            raise ValueError('no_action')
        return self


class LeadPatchResult(BaseModel):
    revision: int


def get_repository() -> PostgresLeadInboxRepository:
    return PostgresLeadInboxRepository()


Repository = Annotated[PostgresLeadInboxRepository, Depends(get_repository)]


def lead_inbox_enabled(site: str) -> bool:
    names = [
        item.strip()
        for item in os.environ.get('BASE2_LEAD_INBOX_SITES', '').split(',')
        if item.strip()
    ]
    return (
        len(names) <= 64
        and all(TENANT_ID_PATTERN.fullmatch(name) for name in names)
        and site in names
        and site == SITE_MANIFEST.get('siteId')
        and any(
            module.get('id') == 'forms' and module.get('enabled') is True
            for module in SITE_MANIFEST.get('modules', [])
        )
    )


def scoped_actor(request: Request, response: Response) -> tuple[str, UUID]:
    site = require_tenant(request)
    if not lead_inbox_enabled(site):
        raise HTTPException(404, 'lead_not_found', headers={'Cache-Control': 'no-store'})
    principal = require_authenticated_principal(request)
    response.headers['Cache-Control'] = 'private, no-store'
    return site, principal.user_id


Actor = Annotated[tuple[str, UUID], Depends(scoped_actor)]


def fail(code: str) -> NoReturn:
    status = {
        'not_found': 404,
        'revision_conflict': 409,
        'note_limit': 409,
        'invalid_action': 422,
        'invalid_transition': 422,
        'invalid_assignee': 422,
        'csrf_failed': 403,
        'body_too_large': 413,
        'media_type_unsupported': 415,
        'invalid_cursor': 400,
    }.get(code, 503)
    detail = f'lead_{code}' if status != 503 else 'lead_temporarily_unavailable'
    raise HTTPException(status, detail, headers={'Cache-Control': 'no-store'})


async def patch_from_request(request: Request) -> PatchLead:
    session_name = str(settings.SESSION_COOKIE_NAME or '')
    if session_name and request.cookies.get(session_name):
        csrf_cookie = request.cookies.get(str(settings.CSRF_COOKIE_NAME or ''), '')
        csrf_header = request.headers.get('X-CSRF-Token', '')
        if (
            not csrf_cookie
            or not csrf_header
            or not hmac.compare_digest(csrf_cookie.encode(), csrf_header.encode())
        ):
            fail('csrf_failed')
    if (
        request.headers.get('Content-Type', '').partition(';')[0].strip().lower()
        != 'application/json'
    ):
        fail('media_type_unsupported')
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > PATCH_LIMIT:
            fail('body_too_large')
        data.extend(chunk)
    try:
        return PatchLead.model_validate_json(data)
    except ValidationError:
        # Never echo a private note or part of a form back in an error body.
        fail('invalid_action')


PatchBody = Annotated[PatchLead, Depends(patch_from_request)]


def run(operation, **kwargs):
    try:
        return operation(**kwargs)
    except (DatabaseError, RuntimeError):
        fail('temporarily_unavailable')


@router.get('', response_model=LeadPage)
def list_leads(
    actor: Actor,
    repository: Repository,
    status: LeadStatus | None = None,
    assignment: Literal['any', 'unassigned', 'member'] = 'any',
    assigneeId: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 25,
    cursor: Annotated[str | None, Query(max_length=2048)] = None,
):
    if (assignment == 'member') != (assigneeId is not None):
        fail('invalid_action')
    site, user = actor
    scope = {
        'kind': 'lead-inbox',
        'site': site,
        'actor': str(user),
        'status': status,
        'assignment': assignment,
        'assignee': str(assigneeId) if assigneeId else None,
    }
    try:
        codec = CursorCodec(str(settings.TOKEN_PEPPER))
    except ValueError:
        fail('temporarily_unavailable')
    before_at, before_id = None, None
    if cursor:
        try:
            position = codec.decode(cursor, expected_scope=scope)
            before_at = datetime.fromisoformat(position['receivedAt'])
            if before_at.tzinfo is None:
                fail('invalid_cursor')
            before_id = UUID(position['submissionId'])
        except (CursorError, KeyError, TypeError, ValueError):
            fail('invalid_cursor')
    rows = run(
        repository.find,
        site=site,
        actor=user,
        status=status,
        assignment=assignment,
        assignee=assigneeId,
        limit=limit,
        before_at=before_at,
        before_id=before_id,
    )
    if rows is None:
        fail('not_found')
    next_cursor = None
    if len(rows) > limit:
        last = LeadSummary.model_validate(rows[limit - 1])
        next_cursor = codec.encode(
            scope=scope,
            position={
                'receivedAt': last.receivedAt.isoformat(),
                'submissionId': str(last.submissionId),
            },
        )
    return {'items': rows[:limit], 'nextCursor': next_cursor}


@router.get('/assignees', response_model=LeadAssigneePage)
def list_assignees(
    actor: Actor,
    repository: Repository,
    prefix: Annotated[str, Query(max_length=80)] = '',
):
    site, user = actor
    rows = run(repository.assignees, site=site, actor=user, prefix=prefix.strip())
    if rows is None:
        fail('not_found')
    return {'items': rows}


@router.get('/{submission_id}', response_model=LeadDetail)
def get_lead(submission_id: UUID, actor: Actor, repository: Repository):
    site, user = actor
    row = run(repository.find, site=site, actor=user, submission=submission_id)
    if row is None:
        fail('not_found')
    return row


@router.patch(
    '/{submission_id}',
    response_model=LeadPatchResult,
    openapi_extra={
        'requestBody': {
            'required': True,
            'content': {'application/json': {'schema': PatchLead.model_json_schema()}},
        }
    },
)
def patch_lead(submission_id: UUID, actor: Actor, repository: Repository, body: PatchBody):
    site, user = actor
    result = run(
        repository.patch,
        site=site,
        actor=user,
        submission=submission_id,
        revision=body.expectedRevision,
        status=body.status,
        assignment=body.assignment,
        assignee=body.assigneeId,
        note=body.note,
    )
    if 'error' in result:
        fail(result['error'])
    return result
