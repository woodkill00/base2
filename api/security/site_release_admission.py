"""Private owner pilot release admission. No ability to attest test evidence."""
from __future__ import annotations

from hmac import compare_digest
from uuid import UUID

from fastapi import HTTPException, Request

from api.middleware.tenant import require_tenant
from api.repositories.identity_admin import require_permission
from api.repositories.lifecycle_release import EVIDENCE, SiteReleaseRepository
from api.routes.lifecycle_release import ReleaseScope, build_lifecycle_release_router
from api.security.identity import is_allowed, require_recent_reauthentication
from api.security.request_auth import require_authenticated_principal
from api.security.site_owner_pilot import require_current_owner_pilot
from api.settings import settings


def authorize_transactional_actor(cursor, site: str, actor: UUID, permission: str) -> bool:
    """Read and lock active membership using the repository's tenant and transaction."""
    if permission == EVIDENCE:
        return False
    cursor.execute(
        "SELECT public.base2_release_member_role(%s) WHERE current_setting('app.tenant_id',true)=%s",
        (str(actor), site),
    )
    row = cursor.fetchone()
    return bool(row and row[0] and is_allowed(row[0], permission))


def admit(request: Request, *, permission: str, mutation: bool) -> ReleaseScope:
    require_current_owner_pilot(request)
    site = require_tenant(request)
    principal = require_authenticated_principal(request)
    if permission == EVIDENCE:
        raise PermissionError
    require_permission(user_id=principal.user_id, tenant_id=site, permission=permission)
    if mutation:
        try:
            if not principal.recently_authenticated:
                raise PermissionError
            require_recent_reauthentication(authenticated_at=principal.authenticated_at)
        except PermissionError as exc:
            raise HTTPException(403, "recent_reauthentication_required") from exc
        name = str(settings.SESSION_COOKIE_NAME or "")
        if name and request.cookies.get(name):
            expected = request.cookies.get(str(settings.CSRF_COOKIE_NAME or ""), "")
            supplied = request.headers.get("X-CSRF-Token", "")
            if not expected or not supplied or not compare_digest(expected.encode(), supplied.encode()):
                raise HTTPException(403, "site_release_not_found")
    return ReleaseScope(site_id=site, actor=principal.user_id)


def pilot_release_router():
    return build_lifecycle_release_router(
        repository=SiteReleaseRepository(authorize=authorize_transactional_actor),
        admit=admit,
    )
