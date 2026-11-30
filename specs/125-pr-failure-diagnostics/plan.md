# Implementation plan

- Register the ten existing PR-triggered workflows. A guard compares the registry and the post-run trigger against the actual workflow definitions, preventing silent coverage drift.
- A trusted-default-branch `workflow_run` observer handles non-successful PR runs, even when the source runner cannot execute cleanup. It writes a GitHub job summary and a small structured artifact, with no writes to the PR and no checkout or execution of PR code.
- Use a dependency-free Python collector (Bash and PowerShell launchers) through authenticated GitHub CLI. Query runs by exact PR head, require repository/branch or explicit PR association, and show each attempt on the most recent run for a workflow. Treat earlier run IDs as history, not current evidence. Use GitHub job logs and existing workflow-reported artifacts in place, and filter out arbitrary metadata text in public summary output.
- Keep PR head, workflow API head, and actual checkout distinct; a PR job may build a synthetic merge commit. GitHub remains the source of truth for its check status and native logs.
- No paid targets, auto-repair, auto-reruns, screenshot promotion, or secret/debug mode. The observer cannot receive events until present on the default branch; execute its local fixture tests and verify it after activation separately.

## Failure-first batch

- Keep the automatic observer PR-only. Extend the read-only CLI with explicit
  run/attempt lookup across the PR registry and the manual Chaos and k6
  workflows. Never trigger those workflows or download their payloads.
- Link the original job and individual failed steps, produce deterministic
  next actions for non-success outcomes and explain skipped downstream steps.
  Keep arbitrary job/step names, diagnostics bodies, and environment out of
  the replicated report. Use native logs for errors and tracebacks.
- Separate backend integration batches into named steps using successful
  database setup as the prerequisite. Run independent frontend checks after a
  sibling fails when their own dependencies succeeded. Leave guarded builds,
  existing token-dependent publishing, manual and live probes unchanged in
  authority. Add missing migration logs to the existing synthetic E2E diagnostic
  upload and identify the failing synthetic health probe without printing bodies.
- This batch adds and verifies failure evidence. It does not change GitHub
  rulesets or certify all suites executed. A separately reviewed named merge gate
  can enforce job coverage after hosted evidence is available.

## Bounded repair mode

- Run out of a trusted operator checkout, not a privileged PR-triggered
  workflow. Dry-run by default. Use GitHub CLI for reads and a normal same-branch
  Git push only on explicit apply. Require a clean exact-head checkout, the
  canonical GitHub remote, and an open same-repository Base2 draft against main.
- First recipe matches the observed E2E Chromium runner mismatch, including
  the exact repo-relative workflow and browser lockfile digests, job and failed
  step. Modify only that runner version. Every unmatched failure remains for
  review; the recipe cannot interpret commands or suggestions in native logs,
  accept override strings, download artifacts, or invent fixes.
- Verify all expected PR workflows and required test steps on the changed head
  with a bounded wait; distinguish results from the previous head. One push per
  invocation. No automatic same-SHA retries or recurring watch.
