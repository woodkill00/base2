"""Operator-only router factory. Do not register it in the public API app."""
from ipaddress import ip_address
from typing import Any
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from api.middleware.tenant import ensure_path_tenant_matches
from api.repositories import site_wizard
from api.repositories.identity_admin import require_permission
from api.security.identity import require_recent_reauthentication
from api.security.request_auth import require_authenticated_principal
from api.security.tenant_context import canonical_tenant_id
from api.services.site_wizard_control import SOURCE, WizardRequest, make_attempt


class CancelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(alias="expectedRevision", ge=1, le=2_147_483_646, strict=True)


def build_local_router(*, pilot_site_id: str, source_commit: str) -> APIRouter:
    """Build only after local launch configuration explicitly admits this site.

    The launcher must bind to loopback and disable proxy-header rewriting.
    Request authentication uses the existing bearer principal, not cookies.
    This adapter never accepts a receipt or starts host subprocesses.
    """
    pilot_site_id = canonical_tenant_id(pilot_site_id)
    if not SOURCE.fullmatch(source_commit):
        raise ValueError("wizard_source_unavailable")
    router = APIRouter(prefix="/site-owner/v1/{site_id}/wizard", tags=["site-wizard"])

    def authorize(request: Request, site_id: str, *, write: bool = False) -> UUID:
        try:
            loopback = request.client is not None and ip_address(request.client.host).is_loopback
        except ValueError:
            loopback = False
        if not loopback or site_id != pilot_site_id:
            raise HTTPException(404, "not_found")
        tid = ensure_path_tenant_matches(request, site_id)
        principal = require_authenticated_principal(request)
        try:
            require_permission(user_id=principal.user_id, tenant_id=tid, permission="operations.manage")
            if write:
                if not principal.recently_authenticated:
                    raise PermissionError("recent_reauthentication_required")
                require_recent_reauthentication(authenticated_at=principal.authenticated_at)
        except PermissionError as exc:
            raise HTTPException(404, "not_found") from exc
        return principal.user_id

    @router.post("/attempts", status_code=201)
    def create(site_id: str, body: WizardRequest, request: Request, response: Response) -> dict[str, Any]:
        actor = authorize(request, site_id, write=True)
        try:
            result, replayed = site_wizard.create_attempt(
                make_attempt(body, site_id=site_id, actor=actor, source_commit=source_commit)
            )
        except site_wizard.WizardConflict as exc:
            raise HTTPException(409, str(exc)) from exc
        if replayed:
            response.status_code = 200
        response.headers["Cache-Control"] = "no-store"
        return result

    @router.get("/attempts/{attempt_id}")
    def get(site_id: str, attempt_id: UUID, request: Request, response: Response) -> dict[str, Any]:
        actor = authorize(request, site_id)
        result = site_wizard.lookup(site_id=site_id, actor=actor, attempt_id=attempt_id)
        if result is None:
            raise HTTPException(404, "not_found")
        response.headers["Cache-Control"] = "no-store"
        return result

    @router.post("/attempts/{attempt_id}/cancel")
    def cancel(site_id: str, attempt_id: UUID, body: CancelRequest, request: Request,
               response: Response) -> dict[str, Any]:
        actor = authorize(request, site_id, write=True)
        try:
            result = site_wizard.cancel(site_id=site_id, actor=actor, attempt_id=attempt_id,
                                        expected_revision=body.expected_revision)
        except site_wizard.WizardConflict as exc:
            raise HTTPException(409, str(exc)) from exc
        if result is None:
            raise HTTPException(404, "not_found")
        response.headers["Cache-Control"] = "no-store"
        return result

    return router
