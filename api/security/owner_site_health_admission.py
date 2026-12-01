"""Selected local pilot's read-only health summary; no collector is scheduled."""
from api.repositories.owner_site_health_sources import (
    DeliverySnapshot,
    build_lifecycle_health_source,
)
from api.routes.owner_site_health import build_owner_site_health_router
from api.security.site_owner_pilot import is_owner_pilot_site


def pilot_site_health_router(*, profile_id: str):
    def delivery_disabled(site: str, limit: int) -> DeliverySnapshot:
        # The supported local pilot deliberately has no outbound form adapter.
        # When one is enabled separately, replace this with a scoped outcome adapter.
        return DeliverySnapshot(site=site, enabled=False, complete=True)

    return build_owner_site_health_router(
        read=build_lifecycle_health_source(
            opted_in=lambda site: is_owner_pilot_site(site, profile_id=profile_id),
            delivery_snapshot=delivery_disabled,
        )
    )
