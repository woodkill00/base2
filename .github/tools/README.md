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
