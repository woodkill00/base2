"""Compile SEO for one approved release. No public routes or storage side effects."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from xml.etree import ElementTree

_SEGMENT = re.compile(r"[A-Za-z0-9._~-]+")
_HOST_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_DEFAULT_RESERVED = frozenset(
    {"/api", "/admin", "/account", "/settings", "/ops", "/health", "/robots.txt", "/sitemap.xml"}
)
_MAX_PAGES = 5_000
_MAX_REDIRECTS = 2_000
_MAX_MEDIA = 5_000
_MAX_PATH = 256


class SeoPolicyError(ValueError):
    """Carries a stable, redacted validation code, not user-provided payloads."""


def normalize_local_path(value: str) -> str:
    """One path key for routes, canonical overrides, sitemap and redirects.

    This first-editor contract admits ASCII unreserved segments only. There is no
    decoding, URL joining, case folding, or query/fragment normalization. Reject
    ambiguous input rather than guessing how an edge server would interpret it.
    """
    if not isinstance(value, str) or not value.startswith("/") or len(value) > _MAX_PATH:
        raise SeoPolicyError("invalid_local_path")
    if value == "/":
        return value
    if "//" in value:
        raise SeoPolicyError("invalid_local_path")
    segments = value[1:].removesuffix("/").split("/")
    if any(segment in {".", ".."} or not _SEGMENT.fullmatch(segment) for segment in segments):
        raise SeoPolicyError("invalid_local_path")
    return "/" + "/".join(segments)


def _canonical_host(value: str) -> str:
    if not isinstance(value, str) or len(value) > 253:
        raise SeoPolicyError("invalid_canonical_host")
    parts = value.lower().split(".")
    if len(parts) < 2 or parts[-1].isdigit() or not all(_HOST_LABEL.fullmatch(part) for part in parts):
        raise SeoPolicyError("invalid_canonical_host")
    return ".".join(parts)


def _text(value: str, *, maximum: int, code: str) -> str:
    if not isinstance(value, str) or len(value) > maximum or not value.strip():
        raise SeoPolicyError(code)
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise SeoPolicyError(code)
    return value.strip()


@dataclass(frozen=True, slots=True)
class SeoDefaults:
    canonical_host: str
    title_template: str
    description: str
    indexing_enabled: bool


@dataclass(frozen=True, slots=True)
class SeoOverride:
    title: str | None = None
    description: str | None = None
    canonical_path: str | None = None
    share_image_path: str | None = None


@dataclass(frozen=True, slots=True)
class ReleasePage:
    path: str
    title: str
    public: bool
    indexable: bool
    metadata: SeoOverride = field(default_factory=SeoOverride)


@dataclass(frozen=True, slots=True)
class ReviewedRedirect:
    source_path: str
    target_path: str
    status_code: int = 308


@dataclass(frozen=True, slots=True)
class PublicMetadata:
    title: str
    description: str
    canonical_url: str
    robots: str
    share_image_url: str | None


@dataclass(frozen=True, slots=True)
class PublicRedirect:
    location: str
    status_code: int


@dataclass(frozen=True, slots=True)
class SeoProjection:
    site_id: str
    release_revision: str
    pages: Mapping[str, PublicMetadata]
    redirects: Mapping[str, PublicRedirect]
    sitemap_urls: tuple[str, ...]

    def sitemap_xml(self) -> bytes:
        root = ElementTree.Element("urlset", {"xmlns": "http://www.sitemaps.org/schemas/sitemap/0.9"})
        for url in self.sitemap_urls:
            entry = ElementTree.SubElement(root, "url")
            ElementTree.SubElement(entry, "loc").text = url
        return ElementTree.tostring(root, encoding="utf-8", xml_declaration=True)


def validate_public_seo_routes(
    *,
    pages: tuple[ReleasePage, ...],
    redirects: tuple[ReviewedRedirect, ...],
    reserved_paths: tuple[str, ...] = (),
) -> tuple[dict[str, ReleasePage], dict[str, str], dict[str, PublicRedirect]]:
    """Compile the same bounded route graph during capture and active rendering."""
    if (
        not isinstance(pages, tuple)
        or len(pages) > _MAX_PAGES
        or not isinstance(redirects, tuple)
        or len(redirects) > _MAX_REDIRECTS
    ):
        raise SeoPolicyError("invalid_projection_input")
    reserved = reserved_seo_paths(reserved_paths)
    route_inventory: dict[str, ReleasePage] = {}
    public_routes: set[str] = set()
    for page in pages:
        if (
            not isinstance(page, ReleasePage)
            or type(page.public) is not bool
            or type(page.indexable) is not bool
            or not isinstance(page.metadata, SeoOverride)
        ):
            raise SeoPolicyError("invalid_page")
        path = normalize_local_path(page.path)
        if path in route_inventory:
            raise SeoPolicyError("canonical_path_collision")
        route_inventory[path] = page
        if page.public and not _is_reserved(path, reserved):
            public_routes.add(path)

    canonical_paths: dict[str, str] = {}
    for path in sorted(public_routes):
        override = route_inventory[path].metadata.canonical_path
        canonical_path = path if override is None else normalize_local_path(override)
        if canonical_path not in public_routes:
            raise SeoPolicyError("invalid_canonical_target")
        canonical_paths[path] = canonical_path
    for target in canonical_paths.values():
        if canonical_paths[target] != target:
            raise SeoPolicyError("canonical_chain_or_cycle")

    redirect_projection: dict[str, PublicRedirect] = {}
    for redirect in redirects:
        if not isinstance(redirect, ReviewedRedirect) or type(redirect.status_code) is not int:
            raise SeoPolicyError("invalid_redirect")
        if redirect.status_code not in {301, 308}:
            raise SeoPolicyError("invalid_redirect_status")
        source = normalize_local_path(redirect.source_path)
        target = normalize_local_path(redirect.target_path)
        if source in route_inventory or source in redirect_projection or _is_reserved(source, reserved):
            raise SeoPolicyError("redirect_source_collision")
        # Requiring a present canonical public page makes redirects terminal:
        # a source cannot also be a page, so a loop or chain is impossible.
        if target not in public_routes or canonical_paths[target] != target:
            raise SeoPolicyError("redirect_target_not_canonical_public")
        redirect_projection[source] = PublicRedirect(target, redirect.status_code)

    return route_inventory, canonical_paths, redirect_projection


def project_active_seo(
    *,
    site_id: str,
    active_revision: str,
    manifest_site_id: str,
    manifest_revision: str,
    opted_in: bool,
    defaults: SeoDefaults,
    pages: tuple[ReleasePage, ...],
    redirects: tuple[ReviewedRedirect, ...] = (),
    approved_media_paths: tuple[str, ...] = (),
    reserved_paths: tuple[str, ...] = (),
) -> SeoProjection | None:
    """Return None on legacy sites. Call only with exact verified active manifest."""
    if type(opted_in) is not bool:
        raise SeoPolicyError("invalid_opt_in")
    if not opted_in:
        return None
    if _text(site_id, maximum=128, code="invalid_site_identity") != site_id:
        raise SeoPolicyError("invalid_site_identity")
    if _text(active_revision, maximum=128, code="invalid_revision") != active_revision:
        raise SeoPolicyError("invalid_revision")
    if (manifest_site_id, manifest_revision) != (site_id, active_revision):
        raise SeoPolicyError("release_identity_mismatch")

    if (
        not isinstance(defaults, SeoDefaults)
        or type(defaults.indexing_enabled) is not bool
        or not all(isinstance(items, tuple) for items in (pages, redirects, approved_media_paths, reserved_paths))
        or len(pages) > _MAX_PAGES
        or len(redirects) > _MAX_REDIRECTS
        or len(approved_media_paths) > _MAX_MEDIA
        or len(reserved_paths) > 100
    ):
        raise SeoPolicyError("invalid_projection_input")
    host = _canonical_host(defaults.canonical_host)
    prefix = f"https://{host}"
    template = _text(defaults.title_template, maximum=120, code="invalid_title_template")
    if template.count("%s") != 1:
        raise SeoPolicyError("invalid_title_template")
    default_description = _text(defaults.description, maximum=320, code="invalid_description")
    reserved = reserved_seo_paths(reserved_paths)
    route_inventory, canonical_paths, redirects_by_source = validate_public_seo_routes(
        pages=pages, redirects=redirects, reserved_paths=reserved_paths
    )
    media_paths = {normalize_local_path(path) for path in approved_media_paths}

    projected_pages: dict[str, PublicMetadata] = {}
    sitemap: set[str] = set()
    for path, canonical_path in canonical_paths.items():
        page = route_inventory[path]
        override = page.metadata
        indexable = defaults.indexing_enabled and page.indexable and route_inventory[canonical_path].indexable
        canonical_url = prefix + canonical_path
        if indexable and canonical_path == path:
            sitemap.add(canonical_url)
        share_image_url = None
        if override.share_image_path is not None:
            image_path = normalize_local_path(override.share_image_path)
            if image_path == "/" or image_path not in media_paths or _is_reserved(image_path, reserved):
                raise SeoPolicyError("unapproved_share_image")
            share_image_url = prefix + image_path
        title = (
            _text(override.title, maximum=180, code="invalid_title")
            if override.title is not None
            else template.replace("%s", _text(page.title, maximum=120, code="invalid_title"))
        )
        description = (
            _text(override.description, maximum=320, code="invalid_description")
            if override.description is not None
            else default_description
        )
        projected_pages[path] = PublicMetadata(
            title, description, canonical_url, "index,follow" if indexable else "noindex,nofollow", share_image_url
        )
    return SeoProjection(
        site_id,
        active_revision,
        MappingProxyType(projected_pages),
        MappingProxyType(redirects_by_source),
        tuple(sorted(sitemap)),
    )


def _is_reserved(path: str, reserved: frozenset[str]) -> bool:
    return any(path.lower() == item.lower() or path.lower().startswith(item.lower() + "/") for item in reserved)


def project_release_manifest_seo(
    *,
    site_id: str,
    active_revision: str,
    manifest_site_id: str,
    manifest_revision: str,
    opted_in: bool,
    defaults: SeoDefaults,
    page_inventory: tuple[ReleasePage, ...],
    manifest_metadata: Mapping[str, Mapping[str, str]],
    manifest_redirects: Mapping[str, Mapping[str, str | int]],
    approved_media_paths: tuple[str, ...] = (),
    reserved_paths: tuple[str, ...] = (),
) -> SeoProjection | None:
    """Bridge M2's keyed release manifest to the typed M5 projection.

    Caller supplies route eligibility and validated media paths from the same
    release, never from draft rows or HTTP input, and defaults from the trusted
    release-bound site profile. The selected revision and manifest identity
    must originate from the authorized pointer read and its verified snapshot.
    """
    if type(opted_in) is not bool:
        raise SeoPolicyError("invalid_opt_in")
    if not opted_in:
        return None
    if (manifest_site_id, manifest_revision) != (site_id, active_revision):
        raise SeoPolicyError("release_identity_mismatch")
    if (
        not isinstance(page_inventory, tuple)
        or len(page_inventory) > _MAX_PAGES
        or not isinstance(manifest_metadata, Mapping)
        or len(manifest_metadata) > _MAX_PAGES
        or not isinstance(manifest_redirects, Mapping)
        or len(manifest_redirects) > _MAX_REDIRECTS
    ):
        raise SeoPolicyError("invalid_projection_input")
    indexed: dict[str, ReleasePage] = {}
    for page in page_inventory:
        if not isinstance(page, ReleasePage):
            raise SeoPolicyError("invalid_page")
        path = normalize_local_path(page.path)
        if path in indexed:
            raise SeoPolicyError("canonical_path_collision")
        indexed[path] = page
    shaped: dict[str, SeoOverride] = {}
    for raw_path, value in manifest_metadata.items():
        path = normalize_local_path(raw_path)
        if path in shaped or path not in indexed or indexed[path].public is not True:
            raise SeoPolicyError("invalid_metadata_route")
        if (
            not isinstance(value, Mapping)
            or not set(value) <= {"title", "description", "canonicalPath", "shareImagePath"}
            or not all(isinstance(item, str) for item in value.values())
        ):
            raise SeoPolicyError("invalid_metadata")
        shaped[path] = SeoOverride(
            title=value.get("title"),
            description=value.get("description"),
            canonical_path=value.get("canonicalPath"),
            share_image_path=value.get("shareImagePath"),
        )
    typed_redirects = []
    for path, redirect in manifest_redirects.items():
        if (
            not isinstance(redirect, Mapping)
            or set(redirect) != {"targetPath", "statusCode"}
            or not isinstance(redirect["targetPath"], str)
            or type(redirect["statusCode"]) is not int
        ):
            raise SeoPolicyError("invalid_redirect")
        typed_redirects.append(ReviewedRedirect(path, redirect["targetPath"], redirect["statusCode"]))
    return project_active_seo(
        site_id=site_id,
        active_revision=active_revision,
        manifest_site_id=manifest_site_id,
        manifest_revision=manifest_revision,
        opted_in=True,
        defaults=defaults,
        pages=tuple(
            ReleasePage(path, page.title, page.public, page.indexable, shaped.get(path, SeoOverride()))
            for path, page in indexed.items()
        ),
        redirects=tuple(typed_redirects),
        approved_media_paths=approved_media_paths,
        reserved_paths=reserved_paths,
    )


def normalize_draft_metadata(
    value: Mapping[str, str],
    *,
    public_paths: frozenset[str],
    approved_media_paths: frozenset[str],
    reserved_paths: frozenset[str],
) -> dict[str, str]:
    """Validate one draft's SEO override without treating its page as public."""
    if not isinstance(value, Mapping) or not set(value) <= {
        "title", "description", "canonicalPath", "shareImagePath"
    }:
        raise SeoPolicyError("invalid_metadata")
    result: dict[str, str] = {}
    for key, item in value.items():
        if key == "title":
            result[key] = _text(item, maximum=180, code="invalid_title")
        elif key == "description":
            result[key] = _text(item, maximum=320, code="invalid_description")
        else:
            path = normalize_local_path(item)
            if key == "canonicalPath" and (path not in public_paths or _is_reserved(path, reserved_paths)):
                raise SeoPolicyError("invalid_canonical_target")
            if key == "shareImagePath" and (
                path == "/" or path not in approved_media_paths or _is_reserved(path, reserved_paths)
            ):
                raise SeoPolicyError("unapproved_share_image")
            result[key] = path
    return result


def reserved_seo_paths(values: tuple[str, ...]) -> frozenset[str]:
    """Use the same conservative route protections in drafting and release."""
    if len(values) > 100:
        raise SeoPolicyError("invalid_projection_input")
    return _DEFAULT_RESERVED.union(normalize_local_path(path) for path in values)
