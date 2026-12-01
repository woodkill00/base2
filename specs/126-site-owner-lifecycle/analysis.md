# Spec-Kit analysis: Feature 126

**Method:** Used the checked-in Spec-Kit analysis categories: duplication, ambiguity, underspecification, constitution, coverage and cross-file consistency. Ran the local prerequisite check, a read-only cross-document trace check, then a separate remediation pass authorized for the feature. Finally repeated semantic and trace checks. The implementation task ledger stays unchecked.

## Initial findings and fixes

| Finding | Severity | Issue | Resolution and verification target |
|---|---|---|---|
| A01 | High | Factory manifests are read from the runner checkout; the factory derives child IDs from profile IDs and cleans its specified output on failure. A reused starter ID/shared output could defeat isolation or cause a false provenance claim. | FR-002 and M1 now bind catalog and source to the same commit, reserve a new valid profile ID and exclusive output, and explicitly test same-starter concurrent creation, mismatched manifests, port collision and owned cleanup (T004–T007). |
| A02 | High | An active preview could retain access after revocation, or recovery could target resources owned by a different site. | Added lease revocation, exact ownership, guarded preview and distinct Compose/network resources. T004–T007 test revoked access and first-site continuity. |
| A03 | High | Atomic database activation did not by itself prevent a cached route or asset showing the wrong public release after rollback. | FR-006 and SC-003 bind reads, assets and cache keys to the active release; M2 includes native warmed-cache publication, failure and rollback checks (T008–T011). |
| A04 | High | The inbox did not say who can see a lead after assignment is invalidated by membership revocation. | FR-010, data model and API contract now require immediate access denial and return to the unassigned queue without preserving contact data beyond its parent policy (T012–T014). |
| A05 | Medium | Redirect and sitemap checks needed a common path identity, including encoded-input handling. | One shared local path normalizer and collision policy across routes, sitemap and metadata, with negative tests and real public GET checks (T018–T020). |
| A06 | Medium | “Stale” and partial link-check behavior could vary across the UI, API and diagnostics. | FR-019 and plan specify a 45-minute expiry, bounded run defaults and separate partial/unknown status; use a test clock (T021–T023). |
| A07 | High | Turning off a milestone did not say what happens to an already-running mutation or active release. | FR-021 and plan now require blocking new work, safe cancel/drain, an explicit tested fallback and no draft activation or data deletion (T002, T024). |

## Follow-up isolation check

A08 (high planning gap): distinct loopback ports isolate listeners, not browser cookies on a shared hostname. Verified against RFC 6265 §8.5 and Base2’s existing project-derived session/CSRF settings. FR-003/FR-020 acceptance now includes two previews in one browser, independent site-scoped session/CSRF/lease checks, selective revocation, and verified loopback binding. Added the fixture to T004/T007 and the quickstart. This is a specification refinement, not an observed runtime regression or completed test.

## Final review

- 6 user stories align with 6 implementation milestones. 22 functional requirements, 4 quality requirements, and 4 measurable acceptance criteria map to 24 uniquely ordered tasks. No missing or unknown references in the trace check.
- No remaining critical/high/medium planning findings identified in the rerun. No constitution exception proposed. The documented test-first, Django → FastAPI → React path, approved design references, existing security gates and staging-only controlled deployment boundary remain in force.
- Verified M1 uses the authoritative existing starter and factory extension points; M3 can run without M2; M2 has no dependency on the later composer and SEO authorship. M4/M5 extend rather than fork the approved release representation. No task requires changes to the two open release drafts.
- Runtime proof still pending: pilot timing; exact existing Compose isolation and module contracts; native PostgreSQL and privacy/retention; warm cache/release failure behavior; approved native screenshots and full CI. These are explicit gates, not planning defects or tests already passed.
