# Triage an existing visual CI failure

Use the failing GitHub Actions attempt first. Download its original visual artifact and copy the artifact SHA-256 from GitHub Actions. Use a checkout of the source tree that run tested (a PR merge preview and the PR branch can be different commits with the same tree). No browser, Docker, snapshot updates, or CI rerun are needed for this diagnosis.

```sh
python .github/tools/visual_evidence_summary.py \
  --archive workspace-124.zip --sha256 "$ARTIFACT_SHA256" \
  --checkout . --source "$CAPTURE_SOURCE_SHA" --tree "$CAPTURE_TREE_SHA" \
  --run "$GITHUB_RUN_ID" --attempt "$GITHUB_RUN_ATTEMPT"
```

The output lists each affected sequence and which tracked fields changed. A changed dependency fingerprint does not mean the approved image still matches. Verify actual images against the original approved references using the locked Playwright comparator before changing any references. If capture was incomplete or the report cannot attribute a refusal, use the original job and step rather than rerunning the whole suite.

For a fix, run only the affected scope and profile via the existing read-only visual workflow. Do not update snapshots. Run the normal release checks on the final candidate.

## Workspace complete-gate timeouts

Inspect the original `complete-gate-workspace-progress-<head>-<run>-<attempt>`
artifact next to that attempt's complete-gate verdict. Match the receipt's
head, source tree, base, run and attempt. Its `gateSummarySha256` binds it to
the exact `gate-summary.json`. It reports the last **observed start**, not
the failed, completed, or active test. Some declared skips emit start markers.
A missing/unverified observation is not proof that nothing ran. Early runner
loss can prevent artifact upload; keep the original attempt and job status.

For targeted diagnosis on the matching Ubuntu runner and approved build
environment, use `npm --prefix react-app run test:workspace-release -- --project=webkit-mobile`
(substitute the recorded project if appropriate). Keep the approved images,
individual timeouts, and release verdict unchanged. A focused check does not
replace a complete release run for merge qualification. Raw command output,
paths, traces, screenshots and any environment values are not in this receipt.

## Inspector security findings

For a security failure, start with the original security job's `sbom`
artifact. In the custom inspector draft, `media-inspector-grype.attribution.json`
pairs the package, installed version, advisory, scored severity, fix state and
fixed versions with the image, Grype version, and SBOM digest. Keep the
original normalized verdict: the scanner exit code alone may not reflect the
repository's severity gate. If only advisory data changed, verify the original
SBOM and replay it with the same pinned scanner and a verified new database
before rebuilding. A replay diagnoses an existing inventory; it does not
qualify a new image.

### Hosted Workspace-only timing probe

Apply the opt-in `run-workspace-gate-probe` label to a same-repository draft
candidate when the release gate's Workspace timing needs investigation. This
runs the original Workspace command on the matching Ubuntu/browser/font setup
with an explicitly bounded 420-second diagnostic limit; the release manifest's
limit and all individual Playwright checks stay unchanged. Compare the resulting
`workspace-gate-probe-<head>-<run>-<attempt>` receipt against the original
attempt. A passing probe verifies only Workspace, never the complete release.
