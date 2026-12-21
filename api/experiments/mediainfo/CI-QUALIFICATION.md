# MediaInfo test image qualification

This branch reuses Base2's existing media-worker Docker targets and Security workflow.
Only an exact push to `test/mediainfo` selects the candidate. The normal FFmpeg build
and its checks remain the default. This is CI only: it does not deploy or qualify a
live site.

The candidate uses the locked Alpine 3.25 package set and the native MediaInfo C
buffer API. The existing ClamAV, Python, qpdf and wheel inputs stay pinned. Media
metadata is not sufficient evidence for audio admission: the worker independently
bounds complete MP3 frames and confirms Vorbis/Opus sample counts against the
exact ordered Ogg links. The signed upload fixtures require the actual MediaInfo
decoder and 900 ms for the mixed-rate chained Vorbis fixture, not the first link's
400 ms. Checkout/image IDs, upload receipts, signed APK/ELF inventory and raw
scanner evidence are retained. Grype still fails on High or worse with no new
exceptions. Missing, skipped, or unbound evidence is a failure.

This is not production parity. The current Ogg candidate bounds decoding to
2 MiB/4,096 pages and rejects multiplexed or unsupported layouts. MP3 admission
does not present an estimated playback duration as authoritative. Keep these
limitations explicit until compatibility and performance on representative uploads
are qualified through the existing CI pipeline.

The application qualification uses the existing isolated Base2 E2E stack and
the same locally built, scanned worker image. A cheap preflight verifies
fresh, signed ClamAV definitions against the actual clock before building
the candidate. It retires the only updater and passes a read-only volume to
the inspector. An unavailable official feed fails closed and retains its
typed stage; the historical scanner fixture is not substituted.

The real HTTP test uses disposable identity-only state, then creates and
uploads fixtures through the app. It checks that the ordinary worker records
the 900 ms mixed-rate Ogg result as MediaInfo-verified and that the truncated
MP3 is not promoted. The workflow retains sanitized per-stage receipts before
teardown. This provides loopback application evidence, not site deployment,
browser, proxy/TLS or complete compatibility qualification.
