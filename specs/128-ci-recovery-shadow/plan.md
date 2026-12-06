# Plan

Use a separate stdlib Python interpreter entry point with Bash and PowerShell
wrappers. The local CLI reads a bounded, normalized JSON snapshot with an
explicit requirements manifest, exact repository/head/tree/base, a time-bounded
provider observation, allocation records, a durable intent ledger and optional
lifecycle events. It has no network client, credential loader or dispatcher.
Projected output has bounded fields; no raw error strings or command output.

A receipt binds exact candidate and job/attempt/allocation identity to a
classified outcome and original artifact digest. A canonical receipt checksum
detects corruption or mismatch. It does **not** prove who created the receipt,
and the original archive is not downloaded by this CLI. Before normalization,
a trusted operator or future adapter must authenticate the provider, verify the
official archive bytes/digest and parse schema-valid safe fields. Do not
provide a mixed candidate/routing namespace or use the report as release proof.

Independent runner allocations and dispatch budget are separate. A
recommendation is a stable digest of candidate + workflow/job/check + slot.
The operator persists that intent externally before any future authorized
action, then supplies the exact observed run/attempt association. A missing
association is a reconciliation blocker. A repeat or process restart cannot
cause a new intent for the same slot. The CLI writes no ledger itself; callers
can use atomic file replacement or a transactional store. A replay with lost
ledger input is not evidence of safety and must not be used to dispatch.

The initial tests replay selected known incidents (not live API integration).
They keep the regular CI and release gate definitions unchanged. A narrow
provenance preflight proves the checked-out candidate/tree, tracked cleanliness
and ancestral review commit even in a partial checkout with sufficient history.

## Out of scope for this draft

Provider adapters, ownership coverage across every workflow, automated retries,
replacement of existing release gates, automatic approval of visual updates,
timings/parallel performance claims, and rollout to other repositories.

## Replay

From the repository root:

```sh
tools/ci-recovery-shadow/ci-recovery-shadow.sh specs/128-ci-recovery-shadow/example.json
python3 tools/ci-recovery-shadow/test_ci_recovery_shadow.py
```

PowerShell: `./tools/ci-recovery-shadow/ci-recovery-shadow.ps1 specs/128-ci-recovery-shadow/example.json`
using the repository's Python runtime. The example is synthetic, with a fixed
replay clock and a placeholder archive digest. It produces exactly one retry
recommendation; **nothing runs**. Output exit code 0 means the input was
interpretable, not that CI passed; exit 2 is a rejected input. The readiness
field only covers the explicitly supplied required manifest.

To check a real review before running a targeted visual test:

```sh
tools/ci-recovery-shadow/ci-recovery-shadow.sh --verify-provenance . HEAD_SHA HEAD_TREE_SHA REVIEW_COMMIT_SHA
```

Use literal full Git SHAs. On a shallow checkout without the history needed
to prove ancestry this fails closed before the browser starts. A receipt
and official gate are still necessary for release.

This pilot lives under `tools/ci-recovery-shadow/`, not the operational
`scripts/` tree. The existing approved visual fingerprint includes every
file under `scripts/`; placing an offline observer there would stale otherwise
unchanged approved references. Keeping the observer separate preserves the
existing fingerprint, comparison rules and evidence ancestry. No visual
code or production entry point imports or invokes this pilot.
