# FFmpeg local reuse shadow

This pilot proves only local reuse on the same private GitHub runner, run
and attempt. It never uploads FFmpeg, creates a remote cache or changes the
existing security workflow. A hit is not a release verdict.

- The unchanged, source-authenticated build recipe is prepared before both
  cold and warm measurements. The binding includes the exact recipe, pinned
  source/context receipts, recipe-script Git tree, platform, Docker/Buildx,
  builder identity, and both refreshed, signature-checked Alpine catalog
  digests. The actual linked APK provenance is retained with the output.
- The cold producer's original runtime acceptance must succeed and its
  receipt must identify both binaries and all staged provenance bytes before
  the bundle is sealed in a mode-0700 runner directory.
- An exact hit verifies every member before publishing a private, separate
  copy to the consuming command. Missing, foreign, changed or corrupt
  evidence is never a hit. A production caller would use the unchanged cold
  build on a miss and log a bounded reason on rejection.
- Both lanes still run the same fresh FFmpeg parity tests. The benchmark
  times an empty-store cold run, an exact hit, and an injected APK catalog
  digest change that must miss. It does not publish binary artifacts, raw
  logs outside ordinary Actions, or a scan report.

Use `python3 -m unittest discover -s tools/ffmpeg-reuse-shadow -p 'test_*.py'`
for the synthetic verifier checks. Use `bash tools/ffmpeg-reuse-shadow/benchmark.sh
--preflight` on a private Linux AMD64 GitHub runner with Docker/Buildx to
prove the authentic input receipt path without a full native build. Omit
`--preflight` for the real cold/hit comparison; install the independent
fixture ffmpeg and DejaVu font first, as in the official security job.

The signed catalog snapshots are unchanged observations immediately before
and after the cold build, not an immutable full package mirror. A later
cross-run design must pin the complete effective package/toolchain closure
and establish authorization, provenance, immutable bytes, and revocation for
any shared producer without exposing compiled artifacts against current
policy. It must still rebuild/verify the consumer's exact inspector image,
generate a fresh SBOM and run Grype on it with the current database. It must
not implicitly allow a PR to publish trusted artifacts or inherit a passed
release/security verdict. Browser lane reuse and scheduling do not change in
this pilot.
