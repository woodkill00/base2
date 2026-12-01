# Feature 126: Base2 Site Owner Lifecycle

**Status:** Draft for implementation review
**Branch:** `126-site-owner-lifecycle`
**Created:** 2026-12-01

## Problem and outcome

Base2 can already generate a child repository from a validated profile, publish individual content records, and receive form submissions. An owner still needs a coherent way to create a site, review changes as a release, and look after the site afterwards. Deliver six independently gated milestones in one feature, starting with a local portfolio or small-agency pilot. Existing sites and the approved Obsidian/Volcano appearance stay unchanged by default.

## User stories and independent acceptance

### US1 — New Site Wizard (P1, first milestone)

An authorized local operator chooses the existing portfolio starter, enters branding, selects Gallery and Contact, and opens an isolated preview. A valid attempt reaches the gallery and accepts a synthetic contact submission locally. An invalid dependency explains what to change before any output is written. A second site gets a different identity; both open with their own content in one browser session. A session or preview lease belonging only to the first site does not authorize the second. Revoking the first leaves the second usable. A failed, canceled or interrupted run identifies its stage, cleans only its own temporary resources, and can be retried. Revoking the operator’s access also invalidates a private preview; repeated cancellation cannot affect a different attempt.

### US2 — Publish and Rollback (P1)

An authorized publisher reviews what changed between the current site and an immutable candidate. Publishing makes exactly that approved candidate visible; revoking or superseding the approval prevents activation. A failed check leaves the previous site serving. Rolling back restores the earlier public version and leaves newer drafts and incoming submissions intact. Existing per-record publication is unchanged outside opted-in sites.

### US3 — Lead Inbox (P1)

An authorized site member sees the existing site's submissions, assigns a lead, adds a private note and marks it handled. Changes made from a stale view do not overwrite newer edits. Expired or privacy-deleted leads and their notes disappear on the documented retention path. No outside notification or sending happens in this milestone.

### US4 — Page and Section Composer (P2)

An editor assembles Hero, Services, FAQ and Contact from approved components, previews the draft with keyboard and phone controls, and sends it through release review. Neither a draft nor an invalid layout affects the public page. An obsolete editor attempting to save over someone else's change is prompted to refresh and review.

### US5 — SEO and Redirects (P2)

An owner sets title, description and share image on an eligible page, then redirects an old local URL to its new URL. Public metadata, sitemap and redirects reflect the active release after publish and rollback. A redirect to an outside host or a route that creates a cycle is not accepted.

### US6 — Site Health Dashboard (P2)

An owner can see the latest release state, broken internal links, and failed form-delivery events where delivery was independently enabled. Each row shows when it was checked and what to do next. Unknown, stale and disabled signals are visibly distinct from healthy. No prospect details, full email addresses, secrets, or another site's evidence appear in the dashboard.

## Requirements

| ID | Requirement |
|---|---|
| FR-001 | Offer the existing portfolio starter, validated brand name, description and supported theme tokens, and a clear summary of selected modules and their prerequisites. |
| FR-002 | Generate using the existing factory from an exact source commit, using the same revision to check module choices and produce output. A replay of the same request returns the existing operation; a new request gives a new child ID and never replaces an existing child's output. |
| FR-003 | Offer an authenticated or loopback-only local preview with approved branding, Gallery, and Contact backed by synthetic/site-scoped data. Do not request hosting, DNS, public certificates, credentials, payment, or email delivery. |
| FR-004 | Report generation stage, failure, cancellation, and retry; cleanup is confined to resources owned by that attempt and verified before reuse. |
| FR-005 | Show a site release diff for supported pages, navigation, metadata, redirects, and validated media. Freeze the exact reviewed revision and record explicit publish approval. |
| FR-006 | Activate one approved release at a time against the expected current revision. Stale, unapproved or failed candidates leave the current public release intact. Each public response and its cached assets must resolve against one release revision, including immediately after rollback. |
| FR-007 | Roll back to a prior known-good release with the same authority and evidence controls. Preserve working drafts, submissions and private operational rows. |
| FR-008 | Expose release/rollback history and health, including actionable failure and recovery state. |
| FR-009 | Show a paginated, site-scoped queue of existing form submissions with status and assignment filters. Guests and members without inbox access receive no data. |
| FR-010 | Permit eligible assignment, private note creation and a finite status flow: New → In progress → Handled, with authorized reopen. Preserve edits on conflicting updates. If an assignee loses site access, the lead returns to the unassigned queue without releasing its history. |
| FR-011 | Carry parent submission retention and privacy deletion into inbox-specific metadata and notes, so the inbox cannot retain a second copy of the person's information. |
| FR-012 | Allow draft editing from a versioned catalog of Hero, Services, FAQ and Contact; validate field types, ordering, supported combinations and approved media. |
| FR-013 | Use existing design and accessibility patterns. Preview unpublished changes without exposing them publicly; composing a draft cannot activate it. |
| FR-014 | Protect concurrent page edits; show a recoverable conflict rather than silently replacing a newer revision. |
| FR-015 | Set title, description, share image and canonical path using existing site metadata defaults when overrides are absent. Exclude drafts and non-indexable routes from discovery. |
| FR-016 | Support reviewed redirects from old public paths to valid same-site targets; reject unsafe targets, loops, chains and collisions with still-active or reserved routes. |
| FR-017 | Keep public link metadata, indexable sitemap, and redirects consistent with activation and rollback. |
| FR-018 | Show site-scoped broken internal links, release status, and recorded form-delivery failures. Indicate source, last check, state and next action. |
| FR-019 | Distinguish disabled, stale, unknown and failed from healthy; use bounded checks of approved sites and never follow user-entered external URLs. A sampled link result older than 45 minutes is stale; no recorded delivery failures is not proof that delivery was attempted. |
| FR-020 | Authorize all operator/editor/publisher/inbox/viewer actions against the chosen site and revalidate that authority at durable execution; audit significant mutations without exposing content or personal data. |
| FR-021 | Make no behavior change for existing profiles until explicitly opted in. Support a safe disable path without deleting data or leaving runnable jobs, and preserve approved reference checks. |
| FR-022 | Show useful empty, loading, retryable failure and permission-denied states for the applicable milestones, without leaking hidden data. |

## Quality and measurable success

| ID | Acceptance measure |
|---|---|
| NFR-001 | Keyboard-only path plus automated accessibility checks with zero serious/critical findings; 390px phone, 1440px desktop, 400% reflow and forced colors on critical UI, using existing browser and reference policies. |
| NFR-002 | Existing CI security, visual, data and runtime gates remain intact. Changed security-, release-, migration- and privacy-critical paths receive direct negative tests. |
| NFR-003 | Runtime diagnostics provide stable error codes, operation/release IDs and stage outcomes with no form body, secret, or raw exception text for users. |
| NFR-004 | All site-scoped mutations and jobs have bounded input, retry, processing and retention; inactivity never triggers an unrequested provider action. |
| SC-001 | Three guided pilot runs on the supported local setup: at least two reach a usable preview within ten minutes from opening the wizard; capture baseline/setup separately and report all three results. |
| SC-002 | Real PostgreSQL acceptance shows no cross-site data in any protected route, release scenario, job, or dashboard projection; one controlled stale mutation loses no work. |
| SC-003 | A native local/staging rehearsal publishes A then B, rejects a stale approval, rolls back B to A with matching public revision evidence across warmed public caches, and proves drafts and incoming submissions survive. |
| SC-004 | The opted-in pilot completes all six independent acceptance scripts; at least one existing non-opted-in fixture passes unchanged reference and functionality checks. |

## Boundaries

No production deployment, DNS or certificate changes, external email, billing, booking, CRM, new public administration surface, arbitrary code, free-form HTML, or free-form design editor. No automatic snapshot approval. Tests use synthetic content; follow-on milestones may require a verified previous slice but do not change or merge PR #89 or #90. This planning package does not claim implementation or passing runtime CI.
