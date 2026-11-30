# Verification and activation

Targeted verification on a clean branch from Base2 main `ada05a0`:

- Collector unit/replay tests cover exact PR identity, fork ambiguity, head change,
  all expected workflows, partial rerun history, native-log and artifact references,
  pagination, missing evidence, and safe event report output.
- Bash CLI smoke with fixture-driven GitHub responses covers failed and skipped
  steps, separate retry attempts, missing workflow, and expired artifact.
- Parsed workflow YAML; checked native PR trigger inventory, read-only permissions,
  trusted default-branch checkout, syntax, and existing command/shell guards.
- No application code changes. No existing test or gate removed or relaxed.

Not executed: native PowerShell in this Linux environment, hosted PR Actions,
live observer activation, or the full Base2 application/release gate. After a
separately authorized draft PR, check the repo guard against the exact PR head.
After a separately authorized default-branch merge, validate a real non-green
PR run end to end from the native check to its observer summary and verify a
later push is reported against the new head. Do not manufacture a red run on a
customer branch or trigger paid/provider operations for smoke testing.

## Failure-first follow-up

- Sixteen collector tests passed, including replay through the actual Bash
  launcher: two failures in one job, a skipped step, a canceled job, and
  available evidence remain visible after a corrected commit reports success.
  Also covered: manual run lookup, invalid attempt, and no runner evidence.
- Parsed all 13 workflows and syntax-checked changed job Bash commands.
  Verified prerequisite-based branching against an early failure, failed setup
  and cancellation. Executed frontend PR scope and synthetic E2E health probes
  with fixtures (healthy and test-support HTTP 503).
- Existing command matrix, shell-parity, file guards and Spec Kit prerequisite
  checks passed. Browser and service integration runs, native PowerShell, the
  live observer and merge protection have not been verified or changed.
- On an approved draft, inspect actual step conclusions on the newest revision.
  To test failure handling on GitHub, use an isolated draft with controlled
  failures in two suites, confirm both native logs and existing evidence are
  readable on the first run, then push a clean fix. Separately test runner/setup
  failure, where no runtime test report is expected. Do not use live targets.

## Bounded repair pilot

- Reproduced the prior policy-test mismatch from the original GitHub log.
  Restored explicit full-scope predicates while retaining independent-step
  continuation and setup checks. All 26 policy regressions passed locally.
- Applied the deterministic runner recipe to the exact old E2E workflow and
  Playwright input digests using the observed browser install error. The only
  E2E change pins Ubuntu 24.04. No dependency changes or audit suppressions.
- All 23 local diagnostics and repair tests passed, including dry-run, one
  normal same-draft push with a mock transport, stale head, wrong step, changed
  inputs, and missing/skipped-check cases. Hosted improvement must be assessed
  using the native checks on the new draft head; no merge is implied.
