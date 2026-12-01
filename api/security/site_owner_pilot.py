"""Temporary owner-pilot admission: explicit local environment and exact profile."""
from __future__ import annotations

import os

from fastapi import HTTPException, Request

from api.middleware.tenant import require_tenant
from api.security.tenant_context import TENANT_ID_PATTERN


def is_owner_pilot_site(site_id: object, *, profile_id: object) -> bool:
    configured = os.environ.get("BASE2_SITE_OWNER_PILOT_SITE", "").strip()
    return (
        os.environ.get("ENV", "development").strip().lower() in {"development", "test"}
        and bool(TENANT_ID_PATTERN.fullmatch(configured))
        and configured == site_id == profile_id
    )


def require_current_owner_pilot(request: Request) -> None:
    from api.settings import SITE_MANIFEST

    if not is_owner_pilot_site(require_tenant(request), profile_id=SITE_MANIFEST.get("siteId")):
        raise HTTPException(status_code=404, detail="not_found", headers={"Cache-Control": "no-store"})
