# Visual and CI pull-request checklist

Use this checklist for changes to test fixtures, approved visual references, runner
configuration, or the release pipeline. Run development checks in WSL; confirm
release evidence in the required GitHub workflow for the exact commit.

- **Fix the failing stage, not the verdict.** Read the first actual error and
  record the run, worker, commit/tree, stage, error, affected cases, and cleanup.
  Make preflight errors visible in the job log before packaging optional
  artifacts. Keep diagnostic, native-check, full-release, and deployment results
  separate. Never report a diagnostic pass as a release pass.
- **Pin source, not just version.** Use the reviewed, versioned browser package
  location and verify its expected size, authenticated digest and package
  identity before extraction or frontend install/build. Log expected and observed
  values. Fail closed if they differ; qualify upgrades separately. Browser preflight
  must prove the actual isolated test renderer, not just its version. Never use
  flags that disable the sandbox to clear a gate.
- **Make synthetic fixture state explicit.** Loopback isolation can make the
  browser report offline; the online Media visual fixture must state its online
  assumption. Keep offline upload pause/resume covered separately. Full-page
  captures can reset touch emulation; check actual touch, coarse pointer, and
  reduced motion immediately before the touch sequence. Do not shrink real tap
  targets or hide UI to match an incorrect baseline.
- **Check stills and sequences separately.** A full-page image failure and
  sequence admission failure are different. The 24 legacy stills must match the
  exact approved inventory; sequence images require paired, source-bound
  manifests and proofs plus verified image digests and unchanged tolerance. An
  environment mismatch is not a pixel pass. Review and approve a changed image
  individually, with an exact old/new digest; retain unaffected image bytes.
  Do not alter a review record just to accept a changed fingerprint.
- **Use the smallest useful run first.** Reuse verified frontend and FFmpeg
  outputs when their pinned inputs are unchanged. Stop before expensive work on
  preflight failure. Start with the affected profile, then the native visual
  matrix, then the required release verdict on the exact PR SHA. Do not rerun a
  failed check unchanged or rebuild FFmpeg for a fixture-only change.
- **Keep release and preview separate.** A preview needs the verified commit,
  staging HTTPS and access controls, a smoke-tested URL, an explicit expiry,
  and confirmed cleanup. A local preview, screenshot approval, or green
  diagnostic does not authorize a production deploy or a merge.

PR notes should identify the original failure, what changed, positive and negative
tests, the exact evidence or run link, and what still needs verification.

## Plan the fixes and the evidence together

Before starting CI, list the likely failure points and the exact evidence needed
to diagnose each one. Assign one owner per independent change. Work in parallel
when the changes do not compete over the same files, branch, or resource, then
combine them in one verified run where safe. If the fixes must be sequenced, say
what depends on what instead of stopping all other work.

For Media reference renewal, retain the source commit/tree, runner and dependency
fingerprints, selected manifest digest, exact binding/schedule digests, and
bounded per-frame checksums. Log safe binding fingerprints before optional artifact
upload. These records support review; they cannot authorize a reference change
or convert a failing native check into a pass.

## Before changing visual fixtures or baselines
1. Freeze the intended release candidate changes before native evidence capture.
   Compare the exact integration commit and base, not a working tree or an
   earlier diagnostic branch. Run the browser-free impact check using both full
   commit IDs:
   `python3 .github/tools/visual_fix_preflight.py --base <base> --head <integration>`.
2. Check the affected consumer list and the per-suite existing vs newly stale
   counts. The tracked visual-input set includes shared test helpers, selected
   app paths and all repository scripts. It covers Media, Workspace, Operations,
   Volcano layout, public journeys and live approved-reference consumers.
   A correct-looking Media fix can still invalidate another suite's metadata.
   This check measures dependency identity, not the runner or pixel verdict.
   Add `--require-suite media` (or the exact named suite you intend to run) to
   stop before a build when its reference inventory is missing or stale. Report
   unrelated blocked lanes separately; do not rerun or renew them blindly.
3. Check browser, fonts, exact runner and sandbox before expensive builds.
   Use focused native checks for the affected release suites and collect the
   failing stage, command category, exact source, runner signature, selected
   reference and first preserved error. Reuse a prior run only if its measured
   inputs and source evidence are still valid for the planned check.
4. Approve only the measured, exact-reference scope. Keep approved thresholds,
   legacy images, gate manifest and required verdict unchanged. New approved
   metadata must carry a verified owner decision and the actual source/tree.
5. Run the required release verdict once against the final reviewed candidate.
   Do not count preflight, a diagnostic comparison, or a skipped case as green.
   Review the post-merge verdict on main separately.

## Carry protected review evidence forward

- Before publishing or starting a release run on the stock Ubuntu label, run
  `python3 .github/tools/visual_runner_coverage.py --head "$(git rev-parse HEAD)"`.
  A reviewed catalog needs separate AWS and Azure receipts for the same source.
  Keep the exact source/tree and protected review/run IDs; do not reapprove known
  evidence only because the job name or wrapper changed.
- The next candidate can reuse the protected review only if the reviewed source
  is an ancestor and the tracked visual input hash still matches. Still and
  sequence inventories must pass separately. A stale source, changed blob,
  missing runner or missing first-cause record must have a named outcome.
- For a missing runner or scope, capture only the missing evidence, on a job
  that performs useful work on either known worker. Do not queue the full gate
  to discover the assigned cloud. Qualify new worker images separately.
- The required release job repeats the cheap source and reference checks before
  downloads, then verifies the protected approvals and actual worker, runs the
  unchanged native suites, and retains the safe result before cleanup. Run the
  full gate once on the final exact PR candidate; re-run only after an identified
  change or an independently confirmed transient failure.
