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

## First dependency-remediation batch

Draft #91's initial repair head passed nine workflows. The npm, pip and
Grype artifacts identified the dependency fixes. The frontend remains on
Storybook 8: its scoped docgen update replaces the vulnerable glob stack,
TypeScript ESLint selects the patched minimatch range, and Axios selects
follow-redirects 1.16.2. The API lock uses the coordinated OpenTelemetry patch,
pyasn1 0.6.5 and pypdf 6.21.4. The media inspector pins the same pypdf wheel
with its verified SHA-256 hash.

Local npm and API/Django Python audits found zero issues; validated the exact
five hashed Linux x86-64 inspector wheels for CPython 3.15. The lint,
type-check, production app build, Storybook build, focused API/media tests,
and dependency/supply-chain/CI policy checks passed. The local Storybook
build used a sandbox-only network-interface fixture and temporary home; no
fixture or relaxation is committed. GitHub still needs to verify Grype and
the container build, lifecycle checks, and image scan that were previously
blocked. No severity thresholds, audit suppressions, or image digests changed.

## Inspector base-image remediation

The image scan on draft head `0399620` found high or critical issues in APKs
from the Wolfi base image; repository scan and image behavior checks passed.
Refreshed only the three Chainguard base references (builder, definition
verifier, production) to immutable Linux AMD64 manifests from the public
registry. Checked the manifests, config and package-database-bearing blobs
against their digests. Both stages contain Python `3.15.2_git20261127-r0`,
Expat `2.11.0-r0` and the glibc/loader family `2.44-r31`. These are above
the report's fixed versions. Builder and runtime still match CPython 3.15,
so the previously verified wheel pins and hashes are unchanged.

No scanner configuration, severity threshold, privilege/security setting,
fixture, or other package/image pin was changed. Local policy and isolation
regressions check the immutable references and stage roles. The GitHub image
build, lifecycle tests, and fresh image scan remain the authoritative check.
