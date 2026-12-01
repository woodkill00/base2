"""Unmounted, private Feature 126 release review and activation contract."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Any, Literal, Protocol
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from api.repositories.lifecycle_release import PUBLISH, READ, ROLLBACK, SiteReleaseRepository
from api.security.tenant_context import TenantBoundaryError, canonical_tenant_id
from api.services.lifecycle_release import ReleaseError

_Mode = Literal['publish', 'rollback']
_Digest = Annotated[str, StringConstraints(pattern=r'^[a-f0-9]{64}$', min_length=64, max_length=64)]
_Generation = Annotated[int, Field(strict=True, ge=0, lt=2**63 - 1)]
_PRIVATE = {'Cache-Control': 'no-store'}


class ReleaseAuthorization(BaseModel):
    model_config = ConfigDict(extra='forbid')
    digest: _Digest
    mode: _Mode
    expectedGeneration: _Generation


class ReleaseActivation(ReleaseAuthorization):
    approvalId: UUID


class ReleaseRevocation(BaseModel):
    model_config = ConfigDict(extra='forbid')
    mode: _Mode


class ReleaseEvidenceView(BaseModel):
    status: Literal['pending', 'stale', 'failed', 'healthy']
    checkedAt: str | None
    action: Literal['run_checks', 'rerun_checks', 'fix_and_rerun', 'review_approval']


class ReleaseDiffView(BaseModel):
    pages: list[str]
    navigation: list[str]
    metadata: list[str]
    redirects: list[str]
    media: list[str]


class ReleaseReviewView(BaseModel):
    releaseId: UUID
    digest: _Digest
    baseGeneration: _Generation
    currentGeneration: _Generation
    changes: ReleaseDiffView
    evidence: ReleaseEvidenceView


class ReleaseHistoryItem(BaseModel):
    generation: _Generation
    releaseId: UUID
    previousReleaseId: UUID | None
    mode: _Mode
    activatedAt: str


class ReleaseHistoryView(BaseModel):
    items: list[ReleaseHistoryItem]


class ReleaseApprovalView(ReleaseAuthorization):
    approvalId: UUID
    releaseId: UUID


class ReleaseActivationView(BaseModel):
    releaseId: UUID
    generation: _Generation
    digest: _Digest


class ReleaseRevocationView(BaseModel):
    approvalId: UUID
    status: Literal['revoked']


@dataclass(frozen=True)
class ReleaseScope:
    site_id: str
    actor: UUID


class AdmitRelease(Protocol):
    """Server-only feature opt-in, selected tenant, membership and auth guard.

    On mutation it must enforce current cookie-CSRF and recent authentication
    policy. The repository independently enforces current write authority.
    """

    def __call__(self, request: Request, *, permission: str, mutation: bool) -> ReleaseScope: ...


_ERRORS = {
    'site_release_not_found': (404, 'site_release_not_found'),
    'site_release_stale': (409, 'site_release_stale'),
    'site_release_evidence_required': (409, 'site_release_evidence_required'),
    'site_release_approval_required': (409, 'site_release_approval_required'),
    'site_release_rollback_unavailable': (409, 'site_release_rollback_unavailable'),
    'site_release_input_invalid': (422, 'site_release_input_invalid'),
    'site_release_mode_invalid': (422, 'site_release_input_invalid'),
    'site_release_digest_invalid': (422, 'site_release_input_invalid'),
}


def _repository_call(fn: Callable, **kwargs: Any):
    try:
        return fn(**kwargs)
    except ReleaseError as exc:
        status, code = _ERRORS.get(str(exc), (503, 'site_release_unavailable'))
        raise HTTPException(status_code=status, detail=code, headers=_PRIVATE) from exc


def build_lifecycle_release_router(
    *, repository: SiteReleaseRepository, admit: AdmitRelease
) -> APIRouter:
    """Return a private router; never mount by importing this module.

    No endpoint can declare health, create manifest data, edit existing
    content, alter opt-in, or initiate provider activity.
    """
    router = APIRouter(prefix='/site-lifecycle/v1/releases', tags=['site-release'])

    def scope(request: Request, response: Response, permission: str, *, mutation: bool):
        response.headers.update(_PRIVATE)
        try:
            result = admit(request, permission=permission, mutation=mutation)
            if not isinstance(result, ReleaseScope) or not isinstance(result.actor, UUID):
                raise PermissionError
            return {'site_id': canonical_tenant_id(result.site_id), 'actor': result.actor}
        except (PermissionError, TenantBoundaryError) as exc:
            raise HTTPException(404, 'site_release_not_found', headers=_PRIVATE) from exc
        except HTTPException as exc:
            detail = (
                'recent_reauthentication_required'
                if exc.status_code == 403 and exc.detail == 'recent_reauthentication_required'
                else 'site_release_not_found'
            )
            allowed_status = exc.status_code if exc.status_code in (401, 403, 404) else 404
            raise HTTPException(allowed_status, detail, headers=_PRIVATE) from exc

    def perm(mode: _Mode):
        return PUBLISH if mode == 'publish' else ROLLBACK

    @router.get('/history', response_model=ReleaseHistoryView)
    def release_history(request: Request, response: Response, limit: int = Query(25, ge=1, le=100)):
        actor = scope(request, response, READ, mutation=False)
        return {'items': _repository_call(repository.history, **actor, limit=limit)}

    @router.get('/{release_id}', response_model=ReleaseReviewView)
    def review_release(release_id: UUID, request: Request, response: Response):
        actor = scope(request, response, READ, mutation=False)
        return _repository_call(repository.review, **actor, release_id=release_id)

    @router.post('/{release_id}/approve', response_model=ReleaseApprovalView)
    def approve_release(
        release_id: UUID, body: ReleaseAuthorization, request: Request, response: Response
    ):
        actor = scope(request, response, perm(body.mode), mutation=True)
        approval = _repository_call(
            repository.approve,
            **actor,
            release_id=release_id,
            manifest_digest=body.digest,
            expected_generation=body.expectedGeneration,
            mode=body.mode,
        )
        return {
            'approvalId': str(approval),
            'releaseId': str(release_id),
            'digest': body.digest,
            'expectedGeneration': body.expectedGeneration,
            'mode': body.mode,
        }

    @router.post('/{release_id}/activate', response_model=ReleaseActivationView)
    def activate_release(
        release_id: UUID, body: ReleaseActivation, request: Request, response: Response
    ):
        actor = scope(request, response, perm(body.mode), mutation=True)
        active = _repository_call(
            repository.activate,
            **actor,
            release_id=release_id,
            manifest_digest=body.digest,
            expected_generation=body.expectedGeneration,
            approval_id=body.approvalId,
            mode=body.mode,
        )
        return {
            'releaseId': str(active.release_id),
            'generation': active.generation,
            'digest': active.digest,
        }

    @router.post('/approvals/{approval_id}/revoke', response_model=ReleaseRevocationView)
    def revoke_release(
        approval_id: UUID, body: ReleaseRevocation, request: Request, response: Response
    ):
        actor = scope(request, response, perm(body.mode), mutation=True)
        _repository_call(repository.revoke, **actor, approval_id=approval_id, mode=body.mode)
        return {'status': 'revoked', 'approvalId': str(approval_id)}

    return router
