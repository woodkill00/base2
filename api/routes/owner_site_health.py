"""Owner-only endpoint. Mount only after durable ownership/source integration."""

from datetime import UTC, datetime
from typing import Callable
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, Response

from api.middleware.tenant import require_tenant
from api.security.request_auth import require_authenticated_principal
from api.services.owner_site_health import Evidence, Health, project


def authenticated_actor(request: Request) -> UUID:
    return require_authenticated_principal(request).user_id


def has_site_owner_role(user_id: UUID, tenant: str) -> bool:
    from api.repositories.identity_admin import membership

    member = membership(user_id=user_id, tenant_id=tenant)
    return bool(member and member['role'] == 'owner')


def build_owner_site_health_router(
    *,
    read: Callable[[str], Evidence],
    actor: Callable[[Request], UUID] = authenticated_actor,
    is_owner: Callable[[UUID, str], bool] = has_site_owner_role,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> APIRouter:
    router = APIRouter(prefix='/site-health/v1', tags=['site-health'])

    @router.get('/summary', response_model=Health)
    def summary(request: Request, response: Response) -> Health:
        actor_id = actor(request)
        tenant = require_tenant(request)
        try:
            authorized = is_owner(actor_id, tenant)
        except Exception:
            raise HTTPException(503, 'site_health_unavailable') from None
        if not authorized:
            raise HTTPException(404, 'site_health_not_found')
        try:
            evidence = read(tenant)
            result = project(evidence, clock()) if evidence.site == tenant else None
        except Exception:
            raise HTTPException(503, 'site_health_unavailable') from None
        if result is None:
            raise HTTPException(404, 'site_health_not_found')
        response.headers['Cache-Control'] = 'no-store'
        return result

    return router
