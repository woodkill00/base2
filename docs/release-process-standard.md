# Release efficiency and stage evidence

Speed up feedback and redo less work without cutting assurance. Every new or
changed release/workflow plan must include a dependency map, material inputs,
required checks, owners, evidence retention and failure-path verification.

| Control | Required behavior |
| --- | --- |
| Exact build reuse | Build once per unique source/tree, platform, lockfile/config input digest, immutable toolchain and trust scope. Consumers verify those fields plus actual artifact bytes. Do not share trusted artifacts or caches with untrusted jobs. Identical content is not permission to reuse across trust boundaries. |
| Independent execution | Run nonconflicting checks in parallel after the exact build. Serialize jobs that mutate the same database, test profile, artifact or release state. No cancellation of required coverage just to improve elapsed time. |
| Release decision | Aggregate every required check for the frozen candidate before merge. An unverified cache, missing artifact, skip, blocked job, timeout, cancellation or runner that never started is not a pass. Verify the final main commit separately. |
| Useful diagnosis | Record check and allowlisted command ID, candidate/tree, run and attempt, relevant prerequisite, actual start/end or observed reason no execution occurred, exit/timeout, safe error category and evidence link. A fixture, encoder or dependency ID must be allowlisted before publication. Preserve earlier attempts and the first failure. |
| Safe reporting | Retain structured categorical evidence publicly; private diagnostic files are restricted to the repo's authorized audience, with explicit retention. Never copy raw console logs, unknown output, credentials, internal paths or personal data into public reports. When safe detail is unavailable, label it unclassified and link to the restricted source only for authorized viewers. |
| Targeted feedback | Correct or classify a failure before retrying, then run the smallest affected lane. Repeat the full mandatory gate only on the final candidate; do not turn a diagnostic pass into release approval. |

## Adoption checks

1. Inventory all triggers and stages for each workflow, including push, PR,
   schedule and manual events if supported. Bind required checks to the workflow
   plan and record start/finish/timeout and observer evidence separately.
2. For **runner never started**, use a separately observed runner/job status.
   No receipt alone means **missing evidence**, not proof of non-execution.
3. For each check, verify a real green path and representative red, setup
   failure, timeout, skip and cancellation paths. Confirm both report availability
   and safe detail for each applicable path. Keep a recorded exception for a
   platform that cannot supply evidence; do not mark it compliant.
4. Measure baseline and candidate elapsed time plus billed runner minutes with
   the same scope. Forward the first failing receipt; do not hide slower jobs
   or infer speedup from a synthetic fixture.
5. Roll out one workflow slice at a time, starting with Base2's exact-commit
   release flow. Apply adapters to active repositories after actual pilot
   evidence; preserve approved scope and defer parked projects unless requested.

The process contract canary exercises real success, failure, timeout and launch
failure in disposable child processes, separately simulates provider-only
states, verifies public output never contains raw diagnostics, and tests reuse
against changed input and tampered bytes. This pilot does **not** change the
current Base2 qualification manifest, coverage/security thresholds, or existing
workflow prerequisites. Its report is not evidence that other workflows have
adopted the contract or that release checks passed.

### Frontend shadow slice

The shadow reproduces the frontend workflow's Node 20, locked dependency install
and production Vite build. It builds once and hands the same-run tarball and
receipt to two independent validation jobs (compiled entrypoints and archive
inventory). Consumers verify source/tree, run and attempt, toolchain, platform,
trust scope and bytes before reading it in place; neither consumer runs the build.
A separately observed failed or missing producer blocks consumption. The shadow
does not replace browser, lint, security, or release acceptance. Adoption in live
workflows requires exact successful hosted evidence and a measured comparison.

### Required full release verdict

The release-process workflow tests the exact GitHub integration commit when a
pull request to `main` is ready for review. Drafts do not spend runner time on
the full gate and do not receive a passing release verdict. If a candidate
changes, qualify the new candidate rather than reusing older results.

Before native setup, the gate verifies the checkout, event identity and full
Git ancestry. The final verdict independently verifies the base-approved gate
inventory, the exact head, base, tree, run and attempt, and every one of the
134 passing results. Missing, skipped, failed, stale or incomplete evidence
does not qualify a merge. The existing label-driven gate remains available
for diagnostics; its result is not the required merge verdict.

Configure `Base2 required full release verdict` as the required status check
only after a hosted pilot produces and verifies the exact result. Require the
branch to be up to date and require pull requests into `main`; do not
substitute a conditional job whose skip GitHub can count as successful. The
status-check source must be GitHub Actions. Do not treat the check name as
protection against workflow edits by someone with permission to change the
gate. Review gate workflow and evidence-tool changes as release-policy
changes. Qualify merge groups separately before enabling a merge queue.

This is a pre-merge qualification. Verify the merged commit's post-merge
workflows separately; a pull request can be green without having merged or
deployed.

### First-attempt evidence

Both full-gate entry points retain an attempt-specific, safe diagnostic
artifact alongside the original release verdict. A later passing retry does
not replace the first failure category. Only verified attempt boundaries
yield a category or exit code; a missing receipt or ambiguous log is evidence
unavailable, not a guessed launch failure. Inspect the matching gate-summary
source and attempt before deciding what to rerun. This artifact does not
publish raw logs or start new jobs.

### Bounded recovery and retrying a build consumer

In the frontend reuse shadow, a consumer selects the successful producer's
immutable artifact ID and attempt, not its own current attempt. The child
verifier checks the original package and receipt digests before running the
unchanged source, tree, input, toolchain, and trust checks. A missing producer,
different bytes, newer producer, or changed runner inputs blocks reuse instead
of rebuilding silently.

A single-job GitHub retry also reruns its dependent jobs. Before using it for
recovery, prove the exact dependent job set is within the approved diagnostic
scope and contains no deployment, publication, or other mutable step. Preserve
the original terminal evidence, confirm the exact candidate is still current,
and require an atomic claim for the sole retry. A test assertion, security
finding, incomplete observation, or malformed artifact is not a transient
runner fault. A shadow recommendation does not issue a provider command and
cannot turn red or unobserved acceptance into green.
