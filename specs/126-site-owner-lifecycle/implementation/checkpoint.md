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
