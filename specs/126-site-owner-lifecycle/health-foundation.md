# M6 site health foundation (T021 / T022)

Integration status: read-only vertical slice against synthetic inputs. Not routed in existing profiles. This does not enable a background job, delivery, any provider, DB persistence, or a deployment.

## Contract

- Build the owner-only FastAPI router with a trusted `read(tenant_id) -> Evidence` adapter. The authenticated endpoint is `GET /api/site-health/v1/summary`. Selected tenant uses the existing `X-Tenant-Id` boundary and active `owner` membership on every read. Wrong-source tenant or unauthorized actor receives the same 404 before any health evidence is returned; the source is not called for a denied owner check. Guest authorization uses the existing bearer principal convention. Successful response is never cacheable.
- The adapter must use only tenant-bound Django source data through the existing RLS conventions. Read release and delivery as independent, already-recorded redacted observations. No source exception strings, raw URLs, request objects, credentials, prospect information, IDs or destinations cross this boundary. A delivery opt-in alone is not evidence of a successful attempt. Use the established operations provenance when that source covers the same site and check; do not call the operations admin API for owner projections.
- `checks` distinguish release state, recorded delivery attempts and approved public internal route catalog. Each can be healthy, failed, partial, stale, unknown or disabled; the latest link measurement is stale after 45 minutes. Affected paths are only pre-approved public **source** route paths of failed links, not the link destination or any input URL. Unknown/disabled has no count, not a synthetic zero. Date/action labels render as text in `OwnerSiteHealth`.
- The internal route inventory is a complete, canonical, already-approved snapshot of publicly eligible routes for this tenant, including eligible redirect entries when integrated, not HTML, request URLs, a client-provided URL list or an external crawler. Scan uses no network. It stops at 60 monotonic seconds, permits up to 200 routes and 50 candidate internal targets per route, and returns partial when it cannot prove complete coverage. Noncanonical internal targets do not become successful evidence. No verified missing evidence becomes healthy. The 15-minute `due` helper expresses cadence only; it starts no work.
- A future opt-in job must durably claim per site and enforce cadence, acquisition limits, provider-free approved catalog, authority recheck, and tenant-bound 30-day (or stricter) retention. Add Django storage only for catalog check observations not already retained by canonical artifact ownership. Persist allowlisted enum state, timestamp, bounded counts and public affected source route keys; never persist raw URLs or form/delivery content. No shadow copies of release/delivery evidence. Test real PostgreSQL membership, scope, expiry and disable/drain before mounting; then prove keyboard, reflow, forced colors and reviewed normal viewport states. No task is marked accepted on the synthetic slice alone.

## Validation

`python -m pytest api/tests/test_owner_site_health.py` through FastAPI TestClient (synthetic trusted adapter and authority; not PostgreSQL); `npm run test -- src/__tests__/owner-site-health.test.jsx` exercises the React page with a synthetic loader. No visual references created.

## Persisted observation draft

The existing persistent site models live in Django's `sitecontent` app. Draft migration `0040_owner_site_health_observation` deliberately follows `0035` in the isolated lane; the integration branch must link it after the preceding Feature 126 migration. It adds one latest link observation per canonical site (no release or delivery records copied), with SQL constraints on the enumerated states, bounded counts and canonical public originating routes. Runtime selects only fresh receipts in its bound tenant and has no write grant. A missing or expired receipt remains unknown. The RLS table rejects access without a tenant binding and scopes local writes/deletes independently.

`build_read_adapter` requires a real opt-in source plus typed, tenant-matched release, delivery and link signals. Do not call any source when disabled. A disconnected delivery source stays unknown; a recorded disabled source is distinct. No check invokes a provider or an arbitrary URL.

There is no configured writer by default. For a deliberate development/test rehearsal, bootstrap a distinct restricted database role before migration and set `BASE2_LOCAL_HEALTH_WRITER_ROLE` on that migration command only. It must not be a runtime or worker role. Use the explicitly passed transaction-bound connection in `record_local_catalog` and `prune_local_expired`; never expose either from an API route. Repeat checks inside 15 minutes cannot replace the same site's latest observation; SQL performs the replacement check atomically. Receipts expire for the runtime after 30 days, and the explicitly run one-site prune can only remove expired rows. No schedule, live source or router is installed. Before wiring workers, bind opt-in and authority to the durable execution transaction and connect the normal tenant retention workflow.

Validated on synthetic loopback PostgreSQL 17.12 with the repo role bootstrap, all API and Django migrations, model/migration parity, one native repository contract, rollback to 0035, and reapply with no configured writer. That proves the isolated migration, not the final integration chain or browser/visual acceptance.

## Trusted release and form signal sources

`api/repositories/owner_site_health_sources.py` provides the one-statement read-only M2 source using scoped workspace SELECTs on the actual pointer, latest transition, and latest evidence for the pointed release. The query verifies matching site, generation and release in the database; it returns no release identifiers, manifests, artifact identifiers, owners, or history actors. Disabled releases remain disabled, no activation or no evidence stays unknown, and the existing 24-hour release-evidence window distinguishes stale from current.

Existing form intake creates disabled, zero-attempt outbox rows; the inbox is not a delivery projection. Neither existing runtime role has a scoped delivery-outcome SELECT capability. The composition helper therefore accepts a trusted, typed snapshot port only, with explicit delivery-enabled status and up to 200 redacted recorded outcomes. A future authorized data source may implement that port without reading recipients or content. The port must cap at the supplied limit and set `complete=False` if evidence was truncated or unavailable in part. No rows, no confirmed attempted outcome, or a disconnected source cannot be represented as healthy. Existing provider enablement, inbox grants and privileged-role assignments are unchanged.

The release query passed a native two-site PostgreSQL 17.12 test against the exact integrated schema at `6a176cc1642473406646f24363552794654865b3`; a deliberately mismatched bound tenant saw no release. The delivery port remains synthetic and no central mount or scheduling was added.

## Explicit local active-release observation

`LocalHealthOperator` is an unmounted typed operator adapter, not an HTTP endpoint or a scheduled job. Supply an admitted development/test site from the trusted selected profile, its exact profile digest, the expected release record/manifest digest and generation, and explicit separate read/write PostgreSQL roles at the same loopback port/database. Connections hardcode `127.0.0.1`; no DSN, host option, provider, HTTP request, public URL or author markup is consumed. The reader uses the site's admitted M2 workspace connection privilege and holds shared locks on the active pointer and state in the same transaction as `SiteReleaseRepository.public_state` while the dedicated writer commits. If either release or profile changed, no write occurs. The redacted catalog reads only public route keys, the validated navigation and redirect lists, and SEO canonical links; it does not parse page/body, fetch targets, touch content, or assert static catalog coverage is a live uptime check. Existing route/time and cadence limits apply. Prune is explicit, one permitted site, expired rows only.

Draft migration `0044_owner_health_release_binding` adds generation/digest stamps to the existing latest receipt. It has no data backfill. Runtime requests use the current active history identity to select a matching stamped receipt; absent, old-generation, digest-mismatched or historical unstamped rows remain unknown. A rollback that selects the same bytes but advances generation does not reuse its old link result. The runtime confirms the current release identity again after reading the link receipt through its separate restricted connection. A changed, missing, or unreadable confirmation leaves release and link status unknown without discarding independent delivery evidence. This is a final read-time check, not an atomic guarantee after confirmation. Link expiry/retention and dedicated DB privileges are unchanged. The isolated lane links 0044 from 0040; the integrated branch must link it after 0043. The actual typed operator relies on integrated M2 `public_state`; no fallback implements it on the original standalone planning base.

Native validation ran on a synthetic isolated PostgreSQL 17.12 copy of the integrated schema, including 0043 → 0044, model parity, pointer-update locking, the minimum cadence, bound receipt reads, and release-generation change. This does not mount or enable UI, create a scheduled job, enable delivery, or accept browser/visual behavior.

## One-shot operator entry point

Use only after the synthetic/local database is migrated through 0044 and the
dedicated local writer role was admitted at migration. Set `ENV=development`
(or `test`), an explicit generated `SITE_PROFILE`, and the exact matching
`BASE2_SITE_OWNER_PILOT_SITE`. Provide the locally assigned
`BASE2_SITE_HEALTH_OPERATOR_ID` (the active owner's UUID), loopback
`BASE2_SITE_HEALTH_DB_PORT` / `BASE2_SITE_HEALTH_DB_NAME`, the existing
`WORKSPACE_DB_USER` / `WORKSPACE_DB_PASSWORD`, and independent
`BASE2_LOCAL_HEALTH_WRITER_ROLE` / `BASE2_LOCAL_HEALTH_WRITER_PASSWORD` via the
operator's private environment. Credentials are not CLI arguments. Use
restricted local DB roles only. The user UUID is verified against current
membership/active account and locked during each action; a role or UUID in the
environment alone does not prove ownership.

```bash
./scripts/site-health-local.sh --observe --confirm-local
./scripts/site-health-local.sh --prune-expired --confirm-local
```

```powershell
.\scripts\site-health-local.ps1 --observe --confirm-local
.\scripts\site-health-local.ps1 --prune-expired --confirm-local
```

The wrappers call the same Python entry point. No flags is a no-op, and an
action without confirmation fails without opening PostgreSQL. Observation
derives the profile digest from the hash-index-verified generated manifest and
the active release identity from native DB state under locks; neither identity,
a URL nor any other site may be supplied by flags. Prune may delete only
expired receipts for the selected site. Results contain bounded statuses/counts
only, with no site payload, raw driver output or credentials. Nothing schedules
the tool or enables providers.
