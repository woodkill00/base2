# Lead Inbox backend integration

- Load the two canonical extension models with an explicit re-export in
  `django/sitecontent/models.py`: `from .lead_inbox_models import LeadInboxNote as LeadInboxNote,
  LeadInboxState as LeadInboxState`. Set migration 0038 to depend on the latest preceding
  lifecycle migration in the integrated graph. It uses the existing sitecontent schema and
  workspace role configured by PostgreSQL role bootstrap; no new secret or database user.
- Add `lead_inbox` to the external router list in `api/main.py` (existing `/api` prefix);
  pass `BASE2_LEAD_INBOX_SITES` to the FastAPI process if enabling a local pilot. The default
  empty value enables nothing. The allowlist accepts at most 64 canonical comma-separated
  tenant IDs and also requires the built-in forms module to be enabled. No email configuration
  or provider activation is involved.
- Use `GET /api/leads/v1` to page by status or assignee; use its signed, expiring
  `nextCursor` with the same filters and identity. Rows omit form fields. The private
  detail `GET /api/leads/v1/{id}` reads the original canonical submitted fields and bounded
  notes. Render those strings as text, not HTML. Responses are private/no-store.
- `GET /api/leads/v1/assignees?prefix=...` returns `{items:[{id,displayName}]}`, up to 50
  active owner/admin choices; it never returns email.
- `PATCH /api/leads/v1/{id}` takes required `expectedRevision` and optional `status`,
  `note` or `assignment` (`keep`, `clear`, or `set` with `assigneeId`). A 409
  `lead_revision_conflict` requires refetch and owner review, not automatic resubmission.
  Send normal tenant, bearer and cookie-flow CSRF request context. Only active site owner/admin
  grants admit triage or assignment in v1.
- Only the scoped workspace db role can execute inbox capabilities. Durable edits revalidate
  actor/assignee membership, lock the canonical form and its inbox state, record a redacted
  site audit event, and reject a stale revision before writing any note. Former/inactive
  members cannot continue triage; assignment returns to unassigned. A parent retention/deletion
  or scrub purges its workflow state and notes; nothing creates a second intake payload.
  Parent retention operations are not a new provider or scheduling engine.
- Contract validation: `pytest -o addopts= -q api/tests/contract/test_lead_inbox_contract.py`.
  Run `django/tests/test_lead_inbox_postgres.py` with `-m integration` against an isolated
  migrated PostgreSQL test database. Standalone Django-created PostgreSQL test databases need
  the existing API ledger bootstrap first, or a restored migrated template (as init/restore
  tests do). Do not pass production or user-data databases to the fixture.
- T014's native browser/operator acceptance, deployment configuration, and integration with
  the other milestones are separate. Tests from this backend slice are not proof of those gates.


## Canonical scrub and retention

The Lead Inbox does not change canonical intake or delivery. On PostgreSQL, an
observed parent payload transition from non-empty to the canonical empty-object
scrub marker discards notes and assignment/status state and records a private
parent-ID-only tombstone. The marker prevents list, detail, retry and new writes
for the scrubbed item, including a writer already waiting for the canonical
parent lock. It adds no content, user, timestamp, delivery or independent
retention. Canonical deletion removes the marker by foreign-key cascade; the
workspace/API database roles and the HTTP routes cannot read it.

An initially empty payload remains genuine intake rather than being inferred
to have been scrubbed. No historical repair guesses at rows already scrubbed
to an empty object while their parent remained live: historical empty intake
and those previously scrubbed rows cannot be distinguished from the current
row alone. A same-value update of an already empty payload without a status,
retention or explicit canonical privacy event is also not a distinguishable
scrub; the ordinary expiry/deletion guards still apply. Any backfill would
require separately verified canonical evidence and is not done by this
migration. The additive migration is intentionally forward-only: removing its
marker would re-admit retired rows. Do not reverse this privacy safeguard by
dropping the marker or restoring old capability functions.

The Compose parameter checks exercise declared default-off wiring and private
API opt-out without touching the canonical intake endpoint. The earlier
two-owner browser evidence used separate loopback TLS services and does not
establish the complete combined Compose ingress, native scrub/race proof or
any outbound workflow. No deployment or delivery is authorized by these
tests.
