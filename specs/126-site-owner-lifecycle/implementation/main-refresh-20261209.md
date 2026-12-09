# Feature 126: current-main integration work

This is a draft verification checkpoint, not release or deployment approval.
Existing sites remain unopted by default. The approved visuals, security policy,
and 90% measured changed-line coverage requirement remain intact.

## Bounded compatibility batch

| First observed problem | Correction and verification | Still required |
|---|---|---|
| Eight merge conflicts against current main | Preserve both Workspace and owner models, newest supported client lockfile versions, both route families, and CI diagnostics scopes. Use a join-only migration for the two existing migration histories. | Fresh hosted checks on the final draft revision. |
| Django fixture failed because the historical Workspace backfill enumerated sibling draft-only and unmanaged tables | Explicitly freeze that migration’s original model selection. Retain the existing durable compatibility rules and identity query. Unit regression confirms owner pilot receipts alone cannot create a legacy public policy. | Run the native current-schema fixture with scoped roles. |
| Wizard workflow missing from CI evidence registry | Register the draft-only pilot and retain the established safe, source-bound job receipt. Missing receipt is not a pass. | Verify its final hosted artifact on the exact candidate. |
| Lead Inbox PostgreSQL-only test partition could not run the existing unit coverage producer | Keep both native tests integration-only and add a meaningful portable constraint and deletion-cascade test. | Exact-source gate and native provider-independent acceptance. |
| Changed-line coverage below policy | Add real owner SEO, wizard/release transaction, transport, composer and inbox tests. Use verified native fixture runs to identify omitted evidence, never substitute an old pass or local result for the release receipt. | Incorporate qualifying native fixtures in the permitted runner, verify whole release coverage and keep fixing meaningful gaps. |
| Render input fingerprint changed | Compare retained browser captures with the invariant approved references before requesting any metadata renewal. Visual-only trials do not grant release approval. | After test inputs stabilize, verify both runtime variants and obtain any scoped owner approval. |

Durable chronology: the first main-refresh draft head `c4df93818904d4e44451e48325d057c8d553fce1`
completed the [native two-preview job](https://github.com/woodkill00/base2/actions/runs/48206075436/job/147970184828)
with two independently isolated synthetic previews and zero external deliveries.
That result applies only to that exact source. The [first isolated visual trial](https://github.com/woodkill00/base2/actions/runs/48206762786)
is retained as regression evidence; it cannot approve subsequent test-input
fingerprints. The release-required verdict is intentionally not issued for
draft PRs; the separate opt-in exact-source gate cannot replace the independent
ready-PR verdict.

## Scope and sequencing

First prove the refreshed draft with bounded unit, native, and existing visual
verification. For M1, the isolated launcher and browser tests are evidence for
its constituents; the single guarded operator flow from request to dispatch to
live preview and its guided responsive acceptance remain distinct. Finish its
opt-in and recovery contracts before relying on it for publish/rollback and
other dependent milestones. Keep the remaining milestones and their exit criteria
in the [task ledger](../tasks.md); no milestone is accepted by this note alone.
