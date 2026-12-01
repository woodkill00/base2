# Feature 126 implementation checkpoint

This is a work-in-progress feature branch. The milestone checkboxes remain open until the complete native scenario for each slice passes. The branch does not deploy or merge anything, and there is no new activation on existing sites by default.

| Milestone | Working code in this branch | Remaining acceptance |
|---|---|---|
| M1 New Site Wizard | Private, versioned attempt ledger and local dispatch with PostgreSQL role and membership checks; real isolated factory builds and generated runtime profile; fail-closed launcher config plus local request UI. | Wire the local operator UI and guarded launcher into one supported workflow. Run the real Compose topology, seed synthetic Gallery and Contact, prove same-browser isolation and selective revocation, review responsive evidence, and time the pilot. Generation is not a running preview. |
| M2 Publish & Rollback | Immutable manifest, private review API/UI, approval and prior-known-good rollback transaction core, with native concurrency and isolation tests. | Wire transaction-bound admission, trusted release materialization and evidence ingestion, public page/cache projection and native browser A → B → A proof. No browser can declare health. |
| M3 Lead Inbox | Existing form intake to a private notes/status/assignment workflow; API and /workspace/leads can be explicitly enabled for the selected site. | Run authenticated browser and non-opted-in regression against the same Compose pilot. Email and outbound notifications remain out of scope. |
| M4 Composer | Versioned private Django drafts, typed editor API and keyboard editor. | Enable only for authorized site, wire to workspace, bind exact draft/media versions to release materialization and review approved rendering. |
| M5 SEO & Redirects | Bounded metadata/redirect/sitemap projection from a single active release, plus private draft editor. | Bind persistent drafts and the release snapshot; prove actual public GET, sitemap, headers and rollback consistency. |
| M6 Site Health | Private owner UI/API contract plus redacted native Postgres persistence and bounded local link observation. | Wire trusted release and delivery sources, durable opt-in, authorized collecting/retention and browser states. Do not report healthy from stale or missing evidence. |

## Pilot lead opt-in

For a disposable local profile, set local Compose build argument BASE2_LEAD_INBOX_UI=true and environment BASE2_LEAD_INBOX_SITES to the exact siteId of the built profile. Use the documented local build/start path. The profile must have Accounts and Forms enabled. Enter /workspace/leads as an owner/admin. The API binds the request to that configured site and still authorizes each operation in PostgreSQL. No credentials, notes or personal data belong in fixtures or commits. Removing the opt-ins hides the feature without deleting intake.

## Validation boundary

The API schema ledger and Django migrations 0036–0041 ran on isolated PostgreSQL 17.12 with separate roles. The wizard admission, revocation, and row security checks, release transactions, and health persistence checks executed in that fixture. Independent Lead Inbox native tests passed, including real synthetic Contact intake to assignment and notes under two restricted roles. Focused Python, React, type and production web build checks passed. Existing visual and security release gates were not changed. Docker-hosted same-browser tests, full feature acceptance and CI are not claimed.

## Owner pilot and native intake follow-up

- The isolated loopback wizard API and local dispatch now support an authenticated request → real child archive → PostgreSQL receipt path. Its actual payload and the brand-specific generated runtime profile were verified with synthetic identities. This never sets previewReady until an independently checked preview works, and this branch does not yet connect the React wizard to the isolated operator service.
- Set BASE2_SITE_OWNER_PILOT_SITE to the exact built siteId and BASE2_SITE_OWNER_UI=true only in a disposable development/test pilot. This enables protected /workspace/seo, /workspace/health, and /workspace/pages/{pageId}/layout with role checks and the exact current site's scoped API, without changing existing pages for unopted sites. SEO additionally requires a pre-provisioned, operator-curated enabled draft row. No new public HTML, sitemap, or redirects are activated from those drafts.
- The release review API is attached only to the selected local pilot. Its repository rechecks active membership within each PostgreSQL transaction, and this app cannot attest test outcomes. A separate trusted adapter must capture exact source revisions and resolve native release-gate evidence; no such source is synthesized by a browser. The accepted composer renderer is available but not used by the current public routes yet.
- The pilot health summary uses redacted active-release metadata and persisted link receipts. Local pilot delivery is disabled. The dashboard has no permission to read inbox notes, send a message, or register a provider check. Collector scheduling and integrated browser verification remain pending.

## Native browser verification: Lead Inbox

The opt-in lead journey passed in pinned Chromium 145.0.7632.6 with a real
React frontend, two explicitly distinct exact-profile local TLS API origins,
and PostgreSQL 17.12 using restricted roles. It exercised Contact acceptance,
owner sign-in and triage, assignment with a private note, and a 409 for a
stale editor while keeping the unsaved text. The second owner could open
their own inbox but received 404 for both foreign read/write attempts.
The database showed no delivery attempt and no email outbox entry.
The only infrastructure stand-in was the Redis rate-limit dependency. See
[the reproducible pilot](../lead-inbox-integration/browser-pilot.md).
This is not full Compose ingress, cross-browser visual approval, or a merge.

M1 has a portable-tested opt-in two-preview acceptance harness, still awaiting
a native Docker host. M2 has an unmounted active-release HTML/SEO projection
with no legacy fallback after opt-in. M5 now has a trusted local inventory and
SEO capture adapter; it does not claim a verified public media bytes route.

## Release-bound link checks

The local Site Health operator now derives its link catalog from the verified
active release, holds that release stable during the scoped database write,
and stamps the observation with the exact generation and manifest digest.
The dashboard ignores old unstamped observations and observations from a
different generation, including a rollback that restores identical bytes.
The migration and row-security behavior passed in PostgreSQL on the
integrated branch. The operator remains explicit and local: no URL fetching,
provider calls, automatic collection, or unverified delivery claims.

## Standalone wizard browser verification

Pinned native Chromium passed the real loopback browser workflow: authenticate
using a synthetic recent owner session, submit a new local site request to the
PostgreSQL ledger, check its state, cancel it, and end the session. The test
verified no browser storage or cookies were written. The standalone React build
is opt-in and not part of the shared public app. The two-site Compose preview
and cross-profile isolation test remain separate gates.

## Native release rollback and pending Docker pilot

A default-off loopback release edge now selects the exact compiled site
profile and canonical local Host, rejects forwarding and related aliases, and
serves one release or fails closed. An actual Uvicorn HTTP and PostgreSQL
row-security test passed publishing A → B → A: restored bytes and a new
cache identity. Suspension returned 503. See
[local edge acceptance](release-local-edge.md).
This does not enable production routing or connect deployed asset/form routes.

The disposable native wizard job ties its image inputs and test run to the
exact feature branch commit. It is limited to an explicitly opened,
same-repository draft PR, has read permissions only, and does not deploy or
merge. The preloader and acceptance harness passed their portable tests; the
current development computer has no Docker daemon, so the hosted test has
not run and no two-preview result is claimed.
