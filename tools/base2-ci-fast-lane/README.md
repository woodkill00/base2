# Isolated Base2 fast lane

This is explicitly invoked and advisory. It cannot issue a required-check
verdict, skip a release check, or change the existing 134-check manifest.
No automatic or required workflow calls it. The original comparison harness still runs
its serial baseline by default; the fast lane doesn't repeat that baseline.

From a clean exact-source checkout with the approved Linux AMD64 browser
runtime, install the official pinned Django and frontend dependencies,
Chromium/Firefox/WebKit and the approved Ubuntu font. Then invoke:

```sh
bash tools/base2-ci-fast-lane/run.sh EXPECTED_HEAD EXPECTED_BASE .venv-django/bin/python
```

The opt-in runner must provide real GITHUB_SHA, GITHUB_RUN_ID,
GITHUB_RUN_ATTEMPT, RUNNER_TEMP, RUNNER_OS and RUNNER_ARCH. It checks the
head and base, then runs the existing production-readiness contract and
Django unit coverage check. A failure blocks the expensive lane. Nothing
automatically retries or launches a full build.

When allowed through, one Obsidian build with the known Layout and Volcano
flags is verified with the existing build-reuse validator. The original
Workspace and Media full matrices run concurrently from byte-verified,
separate read-only copies on ports 4187 and 4188; explicitly isolated Git
history, index, outputs and original assertion configs are retained.
The narrow gate verifies the pinned official test and config blobs, Node,
Playwright and font versions, package and source/run identity, exact
case/project membership and documented conditional skips. It counts
42 executed Workspace passes + 18 declared skips and 24 executed Media
passes + 12 declared skips. No unknown, missing, failed, repeated, flaky, or
unexpectedly skipped result may count as a pass. A rejected lane is
explicitly non-green; the normal official verification remains independent.

The isolated comparison passed all 96 recorded case/project outcomes in
run 48222373785 (serial 443 seconds; shared 328 seconds). That was a single
paired measurement on one hosted runner, not a release or CI-wide estimate.
This integration entry point adds only advisory guards and is not a
protected workflow or automatic fallback. It does not include FFmpeg
reuse or produce new FFmpeg benchmark runs.

## Future manual dispatch

The existing registered **Frontend build reuse shadow** workflow also contains an
explicit manual-only job on this candidate. Its current automatic PR shadow
jobs remain unchanged and cannot run on manual dispatch. The manual job runs
cheap checked-in source and Django checks before installing browsers; it does
not run either check twice. A skipped or failed phase cannot count as success.

GitHub only receives manual events when the workflow with its dispatch trigger
is present on the default branch, so this isolated candidate is not currently
dispatchable. After an authorized rollout, select a ref that contains the
wiring and has current main integrated:

```sh
gh workflow run frontend-build-reuse-shadow.yml --ref BRANCH \
  -f head_sha=EXACT_SELECTED_COMMIT -f base_sha=EXACT_CURRENT_MAIN
```

This will remain advisory with a standard attempt-named job receipt. No
release scope, scan, or site is modified. Nothing triggers a full CI run or
FFmpeg compilation from this manual path.

The manual job keeps `base2-fast-lane-advisory-<run>-<attempt>` for seven
days if the finalizer can run. It records Git-verified head, tree and base
(null if it cannot verify them), GitHub run/attempt, and seven bounded phase
outcomes. The validated package digest and matrix counts appear only on
success. Browser failures retain at most one known case ID and profile
(Workspace before Media, then report order), or a fixed failure reason.
Case IDs follow the one-based title ordering in `matrix_receipt.py`.
No raw browser report or error text is attached. A failed checkout or
hard cancellation can prevent finalization; absence is not a pass.
This receipt is for diagnosis, not an input that authorizes #96 retries:
it provides no authenticated pre-check runner event or exact action closure.
