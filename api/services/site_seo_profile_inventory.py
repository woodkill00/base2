"""Strict inventory from the exact generated profile and existing content types."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from api.security.tenant_context import canonical_tenant_id
from api.services.lifecycle_release import digest, public_path
from api.services.site_lifecycle_seo import ReleasePage, SeoDefaults

# Only first-class, existing client routes. Private routes may appear in a
# profile's navigation and **must not** become public just because they do.
RESERVED_PILOT_ROUTES = (
    "/accept-invitation", "/account", "/admin", "/api", "/assets", "/dashboard",
    "/forgot-password", "/health", "/internal", "/login", "/media", "/operations",
    "/ops", "/preview", "/reset-password", "/robots.txt", "/settings", "/signup",
    "/sitemap.xml", "/verify-email", "/workspace",
)
PAGE_SLUGS = ("about", "privacy", "terms", "accessibility")
_COLLECTIONS: Mapping[str, tuple[str, frozenset[str]]] = {
    "/journal": ("Journal", frozenset({"content"})),
    "/blog": ("Blog", frozenset({"blog"})),
    "/docs": ("Documentation", frozenset({"documentation"})),
    "/events": ("Events", frozenset({"events", "booking"})),
    "/gallery": ("Gallery", frozenset({"gallery"})),
    "/portfolio": ("Portfolio", frozenset({"portfolio"})),
    "/contact": ("Contact", frozenset({"forms"})),
    "/search": ("Search", frozenset({"search"})),
}
_DETAIL_TYPES: Mapping[str, tuple[str, str]] = {
    "blog-post": ("/blog", "blog"),
    "doc-page": ("/docs", "documentation"),
    "gallery-item": ("/gallery", "gallery"),
    "portfolio-item": ("/portfolio", "portfolio"),
}


class SeoInventoryUnavailable(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class StoredPage:
    """Current app content record fields used for existing public route identity."""

    content_type: str
    slug: str
    title: str
    state: str
    sitemap_include: bool


@dataclass(frozen=True, slots=True)
class ProfileSeoInventory:
    site_id: str
    profile_digest: str
    defaults: SeoDefaults
    routes: tuple[ReleasePage, ...]
    reserved_paths: tuple[str, ...] = RESERVED_PILOT_ROUTES
    # No repository API currently serves an unauthenticated, exact immutable
    # image byte route. Asset visibility alone does not authorize byte delivery.
    approved_share_paths: tuple[str, ...] = ()


def _title(value: object) -> str:
    if (
        not isinstance(value, str)
        or not 0 < len(value) <= 120
        or not value.strip()
        or any(ord(char) < 32 or ord(char) == 127 for char in value)
    ):
        raise SeoInventoryUnavailable("seo_inventory_invalid_title")
    return value


def compose_profile_inventory(
    *, site_id: str, profile: dict[str, Any], profile_digest: str, stored_pages: tuple[StoredPage, ...]
) -> ProfileSeoInventory:
    """Use deployment-owned profile and tenant-scoped rows, never editor route data."""
    site = canonical_tenant_id(site_id)
    exact_digest = digest(profile_digest)
    if not isinstance(profile, dict) or profile.get("siteId") != site:
        raise SeoInventoryUnavailable("seo_inventory_profile_mismatch")
    if not isinstance(stored_pages, tuple) or len(stored_pages) > 190:
        raise SeoInventoryUnavailable("seo_inventory_bound_exceeded")
    raw_modules = profile.get("modules")
    domains, seo = profile.get("domains"), profile.get("seo")
    if not isinstance(raw_modules, list) or not isinstance(domains, list) or not isinstance(seo, dict):
        raise SeoInventoryUnavailable("seo_inventory_profile_invalid")
    modules = {
        module.get("id") for module in raw_modules
        if isinstance(module, dict) and isinstance(module.get("id"), str) and module.get("enabled") is True
    }
    hosts = [
        entry.get("host") for entry in domains
        if isinstance(entry, dict) and entry.get("kind") == "canonical"
    ]
    if len(hosts) != 1 or not isinstance(hosts[0], str) or seo.get("indexing") not in {"allow", "deny"}:
        raise SeoInventoryUnavailable("seo_inventory_profile_invalid")
    title_template, description = seo.get("titleTemplate"), seo.get("description")
    if not isinstance(title_template, str) or not isinstance(description, str):
        raise SeoInventoryUnavailable("seo_inventory_profile_invalid")
    defaults = SeoDefaults(hosts[0], title_template, description, seo["indexing"] == "allow")

    pages = {"/": ReleasePage("/", _title(profile.get("name")), True, True)}
    for path, (label, required) in _COLLECTIONS.items():
        if required <= modules:
            pages[path] = ReleasePage(path, label, True, path != "/search")
    for record in stored_pages:
        if (
            not isinstance(record, StoredPage)
            or not isinstance(record.slug, str)
            or type(record.sitemap_include) is not bool
            or record.state not in {"published", "draft", "in_review", "scheduled"}
        ):
            raise SeoInventoryUnavailable("seo_inventory_record_invalid")
        if record.content_type == "page" and record.slug in PAGE_SLUGS:
            path = f"/{record.slug}"
        elif record.content_type in _DETAIL_TYPES:
            prefix, module = _DETAIL_TYPES[record.content_type]
            if module not in modules:
                continue
            if not isinstance(record.slug, str) or "/" in record.slug:
                raise SeoInventoryUnavailable("seo_inventory_record_invalid")
            path = f"{prefix}/{record.slug}"
        else:
            continue
        if public_path(path) in pages:
            raise SeoInventoryUnavailable("seo_inventory_path_collision")
        pages[path] = ReleasePage(path, _title(record.title), record.state == "published", record.sitemap_include)
    return ProfileSeoInventory(site, exact_digest, defaults, tuple(pages[path] for path in sorted(pages)))
