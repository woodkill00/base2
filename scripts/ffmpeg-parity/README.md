# FFmpeg build evidence (Base2 PR #89)

This isolated branch builds and tests a possible FFmpeg replacement. It neither changes PR #89 nor publishes or deploys an image or binary. The build recipe, GitHub Actions logs, and bounded text receipts are public. The existing Base2 merge and security checks are independent and still apply.

The recipe starts from the exact [wader/static-ffmpeg producer commit](https://github.com/wader/static-ffmpeg/tree/5a8b545e932da0dca1e0a3ba17f648b89848b51b). The experiment replaces the FFmpeg and OpenSSL releases with verified upstream sources, uses the exact supported Alpine amd64 image, and preserves the producer's external-library feature set. Runtime fixtures are generated for this verification; they use no user media or production credentials.

See the GitHub Actions run for the first failed stage or the resulting parity and smoke evidence. A successful run demonstrates this candidate's build and scoped compatibility only, not Base2 integration, vulnerability-scan clearance, or merge readiness.

### GitHub Actions evidence

The isolated verification logs a closed progress event when each host phase or
observed BuildKit layer starts or stops. Job artifacts contain build/runtime
progress and outcome JSON; find unfinished stages by looking for `started`
without a completion, cache hit, failure, or cancellation. Layer numbers refer
to that run's BuildKit target, and component labels are optional hints. The
compile-failure receipt can provide more clues for explicit compiler errors.
Progress is kept even if the command times out; if the runner itself is
terminated before uploading, look for the last live `base2Stage` event in the
Actions job log. Raw console traces are private to the runner and not uploaded.

### Encoder failure details

`encoder-diagnostics.json` lists the candidate encode, independent probe,
parameter checks, and independent decode for each codec. It retains the safe
fixture command, exit code or timeout, recognized FFmpeg error text, and what
was blocked. The other codec and independent loopback tests still run when an
encoder fails. Unknown output is counted, not printed into the public job.

To replay both encoder fixtures against an already built candidate without
rebuilding, run locally with the candidate FFmpeg path and an empty destination:

    python3 scripts/ffmpeg-parity/parity_validator.py \
      --encoder-only /path/to/candidate/ffmpeg --encoder-evidence encoder.json \
      --private-encoder-dir ./private-encoder-stderr

Omit the private directory option if you only want the safe JSON. The private
directory must not already exist; at most 16 KiB of stderr per failed command
is saved there with owner-only permissions. It is disabled in CI and must not
be published. An encoder-only replay is diagnostic, not full parity approval.
