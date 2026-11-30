# Feature Specification: Base2 PR Failure Diagnostics

**Feature branch**: `125-pr-failure-diagnostics`
**Status**: Draft

## User journeys

1. A contributor opens or updates a GitHub PR and can identify which checks failed, when, and where to read the exact job logs and available artifacts.
2. A maintainer can collect one compact report for the current PR revision, distinguish failed, canceled, pending, skipped and missing checks, and keep evidence from a previous attempt when a retry passes.
3. A maintainer can fix a bounded group of related failures and push to the same PR, verifying only results tied to the new revision. The system never retries or changes code by itself.

## Acceptance

- Every existing PR workflow is included. Every observed job and all steps with a non-success outcome are accounted for, with run, attempt, job and source identity. Native logs and artifact links are provided without re-uploading raw output.
- A terminal failure, timeout, or cancellation can be indexed independently of the failed runner. If data could not be retrieved, was never generated, or has expired, the report explicitly explains that limit.
- Missing required evidence, an incomplete report, and actual test failures are never presented as green. Reports do not alter GitHub check results or existing merge gates.
- The default report is safe for a public repository: no secrets, environment dumps, raw logs, or arbitrary files are copied. Connectors use read-only access.

## Evidence-first follow-up

- Independent checks continue after a sibling fails; checks that require failed
  setup are reported as blocked or skipped, not passed. Frontend PRs exercise
  the full configured PR-safe frontend suite regardless of changed files.
- A maintainer can inspect a specific CI run, including a push, scheduled, or
  manually dispatched Base2 CI run, and tell whether to investigate a failed
  step, runner startup, timeout, cancellation, or unavailable evidence.
- Reports point to the original failed steps and distinguish later skipped steps
  from the initiating failure. Preserve existing test/coverage thresholds and
  keep evidence collected outside the application secrets/trust boundary.
- No blind reruns. A retry after diagnosis does not erase the original result.

## Bounded repair mode

An operator can name a same-repository draft PR and request one repair round.
The tool reads failures on the exact current head, proposes only versioned,
known fixes, and stops on unknown evidence. With explicit apply, it can push one
validated repair to that draft and verify the new commit. It never force-pushes,
merges, deploys, or adjusts test/security thresholds.
