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
4 MiB/8,192 pages and rejects multiplexed or unsupported layouts. The signed
Opus test exercises a 2,784,526-byte recording with an independently measured
85-second duration. This is not a proof of the 50 MiB product ceiling or of
eight-hour decode within the existing worker budget. MP3 admission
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

## WebM regression fixture

`fixtures/vp9-synthetic.webm` is generated from a synthetic FFmpeg test pattern,
not user content. It is 1,821 bytes (SHA-256
`63a9c2e7a6aa0470942c20803508571e9750fe32bb52c0a8d3c54230f5d0364c`),
one 64 by 48 VP9 stream, 0.600 seconds. Reproduction with the reviewed
FFmpeg 9.1 fixture generator (SHA-256
`7964d40780d4e0774c69d8349039fcfa96d084b4d2f65e838fee05017a4e3fab`):

```sh
ffmpeg -f lavfi -i testsrc2=s=64x48:r=10:d=0.6 -an -c:v libvpx-vp9 \
  -deadline best -cpu-used 0 -threads 1 -fflags +bitexact -flags:v +bitexact \
  -f webm vp9-synthetic.webm
```

FFmpeg is not needed inside CI's MediaInfo worker. The strict verdict requires
WebM MIME, signed duration and stream count from the exact worker image.
This fixture does not establish all WebM codecs or browser playback parity.
