# Diagnosing a Base2 pull request

Open **PR → Checks → Details** for the original named job, step output and log.
Required checks and repository rules, not the diagnostic report, determine
merge eligibility. A green workflow is not proof that every intended job ran.

## Collect the current revision

With Python 3 and GitHub CLI authenticated to GitHub.com (read-only access is
enough), run one command from the checkout. Use the PR number, not the old run
number:

```sh
bash scripts/bash/pr-ci-diagnostics.sh --pr 123
```

```powershell
./scripts/powershell/pr-ci-diagnostics.ps1 --pr 123
```

Use `--json` for structured output, or `--artifact-dir <directory>` for both
formats. A report inventories the ten current PR workflows, lists the most
recent run ID for each and the attempt-specific job links and non-successful
step numbers. Earlier attempts aren't erased by a passing retry. Older run IDs
remain linked separately. A run with no published job (for example, a workflow
syntax/dispatch problem or missing approval) may appear as not observed; open the
PR Checks and Actions pages to investigate. For a different-base PR, branch/path
filters can legitimately result in a missing run. Missing does not mean green.

For one failing job, follow its link, or read the failing step via
`gh run view --repo woodkill00/base2 --job JOB_ID --log-failed`. Use `--log`
instead of `--log-failed` when setup, teardown, or a timeout needs more context.
Do not paste secrets, raw environment data, or real customer data into chat,
PRs, or artifacts. Native logs can be incomplete if GitHub never starts a runner,
the runtime is killed before flushing, or retention expires.

## Diagnose a specific failed run without starting another one

From any registered Base2 CI run, copy the numeric run ID from the GitHub
Actions URL. Omit `--attempt` to see the complete attempt history.

```sh
bash scripts/bash/pr-ci-diagnostics.sh --run 123456789 --attempt 1
```

```powershell
./scripts/powershell/pr-ci-diagnostics.ps1 --run 123456789 --attempt 1
```

This works for existing registered PR, push, scheduled, or manually dispatched
CI runs without starting or modifying them. Inspect the first linked failing
steps and check for additional failure links. A prerequisite failure can cause
later steps to be skipped. If a runner did not start, inspect the workflow
annotation or setup check instead; there is no test output to recover.

Frontend PRs use the full existing local suite. Once dependencies are ready,
a lint or unit-test failure doesn't stop independent builds and browser checks.
Browser tests still require the app build, browsers and approved fonts. The
backend reports unit, type, migration and setup failures separately and splits
the API integration command into four named groups, running sequentially
against the disposable service to avoid contention. E2E prints status codes for
the three synthetic health checks without copying their response bodies. It
retains the first Playwright test failure and links existing browser evidence
and targeted service/migration logs when available. The frontend layout
reporter still uses its existing evidence format; not every browser suite
publishes a trace. This does not opt PRs into live perf, Chaos, or load checks.

## Automatic failure index

Once merged to the default branch, open **Actions → PR CI failure diagnostics**
for the additional summary and seven-day metadata artifact for a completed
non-successful PR workflow. It links the exact original run attempt. It does not
copy raw logs, download or execute upstream artifacts, read PR code, comment,
or change check results. A GitHub event must exist; a workflow that never starts
or emits a completion still needs the PR/Actions fallback. Artifact listings are
run-scoped and may include earlier attempts; links are not proof an artifact was
created by that attempt. Files are not retrieved by this diagnostic process.

## Fix and resubmit

1. Read the failed steps and only the relevant native logs and existing artifacts.
   Note duplicates and downstream skips; keep the original run/attempt link and
   record the smallest reliable reproduction. Fix related failures as one batch.
2. Run the targeted regressions first and leave required tests and gates intact.
   Push the fix to the same PR branch; a new PR is not needed. A same-commit
   retry is a diagnostic retry, not a code fix, and is never started by the index.
3. Recollect the report for the new head. Require exact-source GitHub checks and
   confirm any required evidence unrelated to these workflows separately.
   Stop if there is possible secret exposure, destructive behavior, or a
   persistent infrastructure blocker. Don't automatically loop fixes and pushes.

## Opt-in repair from a trusted checkout

Run these commands in a trusted copy of the repair tool, with GitHub CLI
authenticated for Actions reads. Preview is read-only and lists the failures,
available log evidence, and any applicable reviewed repair:

```sh
python3 -I -B .github/tools/publication/publication_repair.py --pr 91
# Once you have reviewed the plan, use a clean checkout of the exact draft head:
python3 -I -B .github/tools/publication/publication_repair.py --pr 91 --apply
# Continue verifying a published repair without pushing again:
python3 -I -B .github/tools/publication/publication_repair.py --pr 91 --verify <published-head>
```

The legacy Bash and PowerShell launchers bypass the push observer.
Apply also requires Git credentials for the canonical HTTPS origin. Do not
invoke this script from unreviewed PR code or a credentialed PR event. It only
accepts a same-repository Base2 feature draft targeting `main`; no forks or
force push. The initial catalog covers one exact Playwright and runner
mismatch. It is applied only when the failing job and step, error signature,
workflow bytes, package manifest and lockfile all match. Unknown failures,
including dependency audits, stay visible for review. Native failed job logs
are consulted in memory (default cap: 12 jobs); raw logs are not written into
reports or used as instructions. Remaining jobs still have their original links.

A repair commit starts normal PR checks on the same branch; the old attempt is
preserved. Verification waits up to 15 minutes by default and requires the
expected workflows, jobs and designated test steps on the new head. A timeout
or missing/skipped check is not a pass. Nothing starts another repair round,
retries a same-commit run, or merges.

See [publication evidence](publication-evidence.md) for the draft push receipt and separate diagnostic controls.
