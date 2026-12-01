# Tasks: Feature 126 Site Owner Lifecycle

Unchecked boxes are future implementation/QA work. Each milestone ships behind explicit site opt-in and has its own exit decision. Acceptance tasks are contract/fixture work first, then exercised on the completed slice. [P] is intentionally omitted where shared scope or order is not yet proven.

## Foundation

- [ ] T001 Map exact-main generator, site identity, permissions, form persistence/data-rights, metadata and operations evidence paths. Record observed existing behavior and compose baseline; write the test matrix before changing code. (FR-020 FR-021 NFR-002 NFR-004)
- [ ] T002 Define canonical permission matrix, site feature opt-in, audit allowlist and safe disabling. Design migrations and compatibility in `django/common/`, then validate API/UI extension boundaries; existing profiles disabled by default. (FR-020 FR-021 FR-022 NFR-003)
- [ ] T003 Define redacted evidence schema and pass/fail rules with controlled synthetic inputs, timing limits and isolation. Extend existing test runners; keep Bash and PowerShell parity and native Compose. (NFR-001 NFR-002 NFR-003 NFR-004)

## M1 · US1: New Site Wizard

- [ ] T004 Add contract tests for exact input/source (including a different working-tree catalogue), incompatible dependency messages, repeat keys, same-starter distinct profile IDs and isolated Compose resources, same-browser session and CSRF separation on distinct loopback ports, owned cleanup, revoked access, operator access, and no external network/secret side effects using a synthetic pilot. (FR-001 FR-002 FR-003 FR-004 FR-020 NFR-002 NFR-004)
- [ ] T005 Add generation-attempt schema and constraints in `django/common/`; then implement fixed local runner handoff around `scripts/python/create_base2_site.py` and typed API under `api/routes/`, including exact-commit manifest binding, reserved factory IDs and private output, idempotency, lease/port revocation and owned retry/cleanup. (FR-001 FR-002 FR-003 FR-004 FR-020 NFR-003)
- [ ] T006 Build wizard screens under `react-app/src/pages/` with brand tokens, dependency explanation, local preview link, progress and safe retry/cancel states. (FR-001 FR-003 FR-004 FR-022 NFR-001)
- [ ] T007 Run three timed guided owner journeys plus approved desktop/phone reference tests; create two isolated children from the same starter; exercise simultaneous generation, isolated cleanup and one forced port conflict; revoke A’s preview while verifying B still works in the same browser, assert loopback-only binding and equivalent guards on all local entry points, and verify non-opted existing site. Capture native logs. (FR-001 FR-002 FR-003 FR-004 FR-020 FR-021 FR-022 NFR-001 NFR-002 NFR-003 NFR-004 SC-001 SC-002 SC-004)

## M2 · US2: Site Publish and Rollback (after M1)

- [ ] T008 Add acceptance contracts for candidate immutability, stale/revoked approval, two concurrent attempts, public pointer and warm-cache consistency, failed activation and rollback preserving drafts/submissions. Use exact native public traffic and PostgreSQL test fixtures. (FR-005 FR-006 FR-007 FR-008 FR-020 NFR-002)
- [ ] T009 Add canonical release/approval and pointer transitions in Django; then expose FastAPI review/apply/history/recovery commands through stable contracts. Protect expected revision, bind public cache and projection lookups to it, and preserve original site. (FR-005 FR-006 FR-007 FR-008 FR-020 NFR-003 NFR-004)
- [ ] T010 Build mobile and desktop review, diff, approval, history and rollback interface; require distinct approval and rollback, with failure and evidence visible. (FR-005 FR-007 FR-008 FR-022 NFR-001)
- [ ] T011 Run native A → B → A and failed/stale approval, race, warmed cache and visibility cases, plus legacy per-record, intact draft/inbox and non-opted reference checks. (FR-005 FR-006 FR-007 FR-008 FR-020 FR-021 FR-022 NFR-001 NFR-002 NFR-003 NFR-004 SC-002 SC-003 SC-004)

## M3 · US3: Lead Inbox (after M1; independent of M2)

- [ ] T012 Add contract cases for permission/routing, paging, assignment including removed members, private notes, state transition races and coordinated privacy deletion of submission and note. (FR-009 FR-010 FR-011 FR-020 NFR-002)
- [ ] T013 Extend canonical form submission control in Django, then implement typed existing-intake query/actions via FastAPI without cloning payloads or enabling delivery. Unassign on membership revocation without losing authorized history. (FR-009 FR-010 FR-011 FR-020 NFR-003 NFR-004)
- [ ] T014 Build assignment, filters, notes, handle/reopen and conflict UX. Exercise normal form intake then member triage on real PostgreSQL, expired/deleted rows, revoked assignee access and cross-tenant access and unchanged disabled form behavior. (FR-009 FR-010 FR-011 FR-020 FR-021 FR-022 NFR-001 NFR-002 NFR-003 NFR-004 SC-002 SC-004)

## M4 · US4: Page and Section Composer (after M2)

- [ ] T015 Write tests for page draft version checks, typed block rules, safe media, private preview and exact release binding. (FR-012 FR-013 FR-014 FR-020 NFR-002)
- [ ] T016 Extend canonical content models and FastAPI for versioned draft layouts, then implement bounded catalogue UI, keyboard reordering and existing design preview. Include reviewed layout in M2's release manifest. (FR-012 FR-013 FR-014 FR-020 FR-022)
- [ ] T017 Run native responsive and visual acceptance including simultaneous edits, draft exclusion, existing profile evidence and reversible activation. (FR-012 FR-013 FR-014 FR-020 FR-021 FR-022 NFR-001 NFR-002 SC-004)

## M5 · US5: SEO and Redirects (after M2)

- [ ] T018 Test default and override precedence, one shared canonical path normalization (including encoded separators), cycles/chains/collisions, no draft indexing, permission and release/rollback consistency. (FR-015 FR-016 FR-017 FR-020 NFR-002)
- [ ] T019 Extend canonical metadata and redirect models and existing FastAPI public projections; then build owner edits and conflict UX. Preserve defaults and add these entries to the same M2 release manifest. (FR-015 FR-016 FR-017 FR-020 FR-022)
- [ ] T020 Run public GET/header and sitemap checks through current/rollback versions, authorized overrides, rejected redirects, and unchanged existing routes. (FR-015 FR-016 FR-017 FR-020 FR-021 FR-022 NFR-001 NFR-002 SC-004)

## M6 · US6: Site Health Dashboard (after M2 and M3)

- [ ] T021 Write synthetic contract cases for stale, disabled, healthy, failed and unknown checks, partial/empty evidence, 45-minute stale clock, safe provenance, access boundaries and sanitized actions. (FR-018 FR-019 FR-020 NFR-003 NFR-004)
- [ ] T022 Define canonical health projection storage where required, then implement FastAPI projection of bounded internal links on approved origins (15-minute cadence, 200 routes/60 seconds), recorded delivery attempts and release state; finally build owner-only UI with dates, filters and next actions. (FR-018 FR-019 FR-020 FR-022)
- [ ] T023 Exercise bounded scanning, missing and partial signals, stale timestamps, missed runs, authorization and redaction in the actual pilot and existing profile. Keep delivery disabled unless separately enabled. (FR-018 FR-019 FR-020 FR-021 FR-022 NFR-001 NFR-002 NFR-003 NFR-004 SC-002 SC-004)

## Draft PR #92 repair batch

- [ ] T025 Preserve the first Docker failure and separate cleanup evidence using only fixed operation, stage, service, status and exit values. Regress ownership, redaction and TCP readiness before Docker rerun; close only after the exact native evidence is available. (NFR-002 NFR-003 NFR-004)
- [ ] T026 Repair check discovery, API runtime typing and test fixture isolation, and cover new owner routes in the existing UI policies. Keep all required checks and approved visual references unchanged. (FR-020 FR-021 FR-022 NFR-002 NFR-004)

## Final cross-milestone integration

- [ ] T024 Verify exact-source complete CI with no baseline/threshold changes. Run integrated pilot and non-opted fixtures against supported desktop/mobile browsers, zoom/forced-colors, migration/restore, retention, warmed-cache release rollback, safe opt-out/drain, and redaction. Publish evidence and implementation notes, not a live site. (FR-020 FR-021 FR-022 NFR-001 NFR-002 NFR-003 NFR-004 SC-001 SC-002 SC-003 SC-004)
