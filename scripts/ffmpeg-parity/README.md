# FFmpeg build evidence (Base2 PR #89)

This isolated branch builds and tests a possible FFmpeg replacement. It neither changes PR #89 nor publishes or deploys an image or binary. The build recipe, GitHub Actions logs, and bounded text receipts are public. The existing Base2 merge and security checks are independent and still apply.

The recipe starts from the exact [wader/static-ffmpeg producer commit](https://github.com/wader/static-ffmpeg/tree/5a8b545e932da0dca1e0a3ba17f648b89848b51b). The experiment replaces the FFmpeg and OpenSSL releases with verified upstream sources, uses the exact supported Alpine amd64 image, and preserves the producer's external-library feature set. Runtime fixtures are generated for this verification; they use no user media or production credentials.

See the GitHub Actions run for the first failed stage or the resulting parity and smoke evidence. A successful run demonstrates this candidate's build and scoped compatibility only, not Base2 integration, vulnerability-scan clearance, or merge readiness.
