# M3 native browser pilot

This is an explicit, synthetic local pilot. The normal Playwright suite skips it unless
`BASE2_M3_E2E=1`. Never enable it for a public, shared, or production origin/database.

## Prepare

1. Make a disposable database named `base2_e2e_leads` (or `base2_e2e_leads_<alphanumeric>`)
   on loopback. Use the existing PostgreSQL role bootstrap, API ledger migration, and all
   Django migrations. Run the API with its ordinary restricted API/workspace DB roles.
2. Generate a **local fixture build** from a forms-and-accounts profile such as
   `journey-reference`, with two new site IDs such as `lead-e2e-primary` and `lead-e2e-secondary`. Use the
   matching frontend and API profile for primary, and a distinct local TLS API origin
   with the secondary site profile. This is required because a server does not accept
   Lead Inbox requests for a tenant other than its resolved profile. Enable the existing storefront build switch
   `BASE2_LEAD_INBOX_UI=true` / `VITE_BASE2_LEAD_INBOX=true` as appropriate and set
   backend `BASE2_LEAD_INBOX_SITES=lead-e2e-primary,lead-e2e-secondary`. Keep localhost
   TLS, normal scoped session/CSRF cookie names, and all existing auth requirements.
3. Keep delivery adapter disabled, no mail provider configured, and do not run outbound
   delivery workers. Nothing in the pilot requires or approves delivery. Bind the existing
   ingress to loopback. The test intercepts and blocks navigation/resource requests out of
   the configured origin; API/browser requests always start at that same origin.
4. Supply the following environment variables to the seed and/or test process, without
   saving credentials in tracked files. The DB URL points to the isolated database above.
   Only the seed needs schema-owner access; use a separate read-only verifier role for the
   browser when available, with only the SELECT grants needed by the test.

   | Name | Required value |
   |---|---|
   | `BASE2_M3_E2E_ORIGIN` | Primary loopback HTTPS browser origin |
   | `BASE2_M3_E2E_OTHER_ORIGIN` | Distinct secondary loopback HTTPS API origin |
   | `BASE2_M3_E2E_SITE` | Primary fixture's exact profile ID, e.g. `lead-e2e-primary` |
   | `BASE2_M3_E2E_OTHER_SITE` | A different fixture tenant, e.g. `lead-e2e-secondary` |
   | `BASE2_M3_E2E_OWNER_EMAIL`, `BASE2_M3_E2E_OTHER_OWNER_EMAIL` | Distinct synthetic `@example.invalid` addresses |
   | `BASE2_M3_E2E_OWNER_PASSWORD`, `BASE2_M3_E2E_OTHER_OWNER_PASSWORD` | Distinct synthetic fixture passwords of 16–128 characters |
   | `BASE2_M3_E2E_DATABASE_URL` | Loopback `postgresql://...` URL for the disposable DB |
   | `BASE2_M3_E2E_PSQL` | Optional local `psql` binary override |

5. From the repository root, seed the existing user and membership tables explicitly:
   `BASE2_M3_E2E_SEED=1 python -m api.tests.fixtures.seed_lead_inbox_e2e`.
   This sends no invitations or verification emails. The seed refuses unexpected existing
   fixture rows, non-loopback databases, and non-synthetic addresses.
6. From `react-app/`, run
   `BASE2_M3_E2E=1 npm run e2e -- e2e/lifecycle/lead-inbox-native.spec.ts`.

## What it proves

The browser submits through the ordinary Contact page and follows the 202 receipt into the
private owner's actual inbox. Two tabs create a revision race; the stale update receives 409
and stays a local draft until review. The second owner is signed into a different allowed tenant
and can read its own inbox but cannot fetch or modify the first tenant's lead. The verifier confirms the
canonical delivery row remains disabled, queued and unattempted and no email outbox entry
was created for the synthetic contact. No baselines, credentials, screenshots, videos, or traces
are written by this acceptance case.

## Verified synthetic rehearsal

The journey passed in pinned Chromium 145.0.7632.6 on the integrated Feature 126
checkout using the real React UI over loopback TLS, real FastAPI auth/contact/inbox
routes, and independently scoped Postgres 17.12 API/workspace roles. Both synthetic
site profiles and a separate TLS origin for the second tenant were active. The isolated
rehearsal replaced only the Redis rate-limit service with deterministic allowed
responses and did not start any delivery worker. This validates the M3 journey and
database state, not the full Compose ingress or broader cross-browser release gates.
