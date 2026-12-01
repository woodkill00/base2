# M5 SEO active-release projection seam

`api.services.site_lifecycle_seo.project_release_manifest_seo` compiles one exact
verified active release for one opted-in site. It returns `None` for legacy sites
without inspecting the M5 inputs; keep the build-time site profile and ordinary
public metadata behavior for those sites. It performs no database, network, or
routing operation. Use it once when checking an immutable candidate (with its
expected candidate identity) and again with the selected active release on
reads. The projection does not grant approval or update a pointer.

Supply the separately verified site ID and exact release identity from M2's
transactional pointer and matching snapshot. Read the canonical hostname, title
template, description and indexing policy from the trusted site profile bound
to that release. Collect all known routes, including inactive/draft route paths
for collision detection; only approved public entries are published. Bind the
approved media path list to the site, release, and validated media registry, not
to editor input. Pass currently reserved/static route namespaces explicitly as
needed in addition to the conservative defaults.

- `metadata` uses M2's existing path-keyed map. Supported values are optional
  text `title`, `description`, `canonicalPath` and `shareImagePath`.
  Unset values keep existing title-template and profile description behavior.
- `redirects` uses M2's path-keyed map: `targetPath` and numeric `statusCode`
  (301 or 308). `location` in the public result is a relative same-site path,
  and original request query parameters are not appended. Canonical targets
  must be terminal published pages; sources cannot own any inventory/reserved
  route. Do not use redirect output to construct an external URL.
- Initial editor paths accept ASCII unreserved segments; a trailing slash is
  normalized while case stays intact. Encoded, Unicode, dot-segment, query and
  fragment paths are not admitted. Preserve existing legacy URL behavior
  rather than coercing unsupported routes to this new policy.
- A public page is not inherently indexable. Global indexing, page policy and
  canonical target eligibility all matter; sitemap lists only approved
  self-canonical indexable pages. Render metadata as text/attributes rather
  than trusting it as HTML.
- Scope public cache and metadata responses to exact site and active revision
  (and the release digest where available); ensure rollback invalidates or
  avoids older unversioned cache entries. Integration must test actual HTTP
  headers, sitemap, and warmed-cache behavior on a local activated pilot.
  Pure projection fixtures exercise exact revision binding but are not that
  integration proof.

## Draft editor (unmounted component)

The `SeoRedirectEditor` view in `react-app/src/components/site-lifecycle/`
takes an authorized site ID and stable `loadDraft` and `saveDraft` callbacks.
Mount it only after the existing owner capability gate; mount no route for a
site that has not opted in. Load accepts `{siteId, signal}`. Save accepts
`{siteId, expectedVersion, change, signal}`, returning a refreshed
`SeoDraft` with the same site ID and a new opaque version. Transport should
throw a typed status (403/404 inaccessible, 409/412 version conflict, 400/422
validation). The UI does not trust raw error messages or retry writes whose
outcome is unknown. Recovery from a durable conflict requires an explicit
reload; before reloading, text remains available to copy.

Changes are a discriminated union of `metadata` (replace one page's SEO
overrides, omission means default), `upsertRedirect` (local source plus
approved destination and permanent status), and `removeRedirect` (local
source, affects draft only). Distinguish newly created redirect sources from
editing an existing source in the UI; the server must still independently
validate all fields, reauthorize the selected site, and enforce the expected
version atomically. Switching sites aborts the old requests and removes its
editing session even if a late result arrives. The callback is not
implemented here. A save in this editor neither publishes nor approves.

## Draft API, persistence, and immutable capture

Owner draft transport: `GET /api/owner/v1/sites/{siteId}/seo-draft` and
`PATCH /api/owner/v1/sites/{siteId}/seo-draft`. Forward the selected site as
`X-Tenant-Id` plus the existing bearer authorization; when the site's
session cookie is present, supply the existing CSRF cookie and header.
PATCH sends JSON `{siteId, expectedVersion, change}`, where change is the
editor union above. The JSON request is limited to 8 KiB before validation;
a body error returns a stable code and does not echo field values. The
response is `SeoDraft`, with no-store caching. Absent/disabled, mismatched
tenant and inaccessible owner membership appear unavailable, not as site or
draft discovery. Draft writes and redacted audit events commit together.

Django migration `0042_site_seo_draft` creates no initial rows. The owner API
cannot create a new row, alter enablement or modify inventory grants.
An authorized local operator provisions a site row with validated typed
inventory (`path`, `title`, `public`, `indexable`), approved local image paths
from that site's validated media registry and reserved routes. Row defaults
are disabled, and an enabled row without usable route inventory fails
closed. Update an existing row's opaque version **in the same operator
transaction** if you change its inventory/enablement; do not carry stale
draft approval or stale browser edits across the change. Never seed this
from editable browser-supplied inventories. Keep changes opted in and
local/release-controlled; no existing site's public behavior is enabled here.

When creating M2 immutable review evidence, after authorization and before
committing the candidate, call `capture_seo_candidate` using the same
tenant-scoped DB transaction/cursor, expected SEO draft version, verified
candidate route inventory, trusted profile defaults and already approved
image paths tied to the candidate. Embed returned `metadata` and `redirects`
in the candidate manifest and bind `seoDraftVersion` plus trusted
profile/media identity into its exact review evidence. The capture locks the
draft row until candidate transaction completion and validates again against
the candidate (not the mutable draft catalogue). Metadata on paths excluded
from that release remains saved in the draft and is not embedded. An
incompatible redirect or now-unapproved media choice invalidates candidate
capture rather than silently skipping it. Never use the mutable row to
render public pages, serve an active release or roll back. Root integration
must mount the separately scoped draft router under `/api` and wire editor
callbacks behind the capability, not expose this store as a public route.
