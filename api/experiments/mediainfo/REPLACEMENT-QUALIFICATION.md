# MediaInfo replacement qualification

Security run 50787412630 passed on `test/mediainfo` at
`3fee1d1be006acf14f4f9838d69df6edd9df366b`. It qualifies that scoped worker and
its existing fixtures, not full FFmpeg replacement, the PR release gate, or a
live preview. Keep the legacy PR/release/preview path unchanged until the exact
candidate has all the evidence below. Do not change upload policy, use an
FFmpeg fallback to make this experiment pass, or bypass a security or release gate.

| Area | Prerelease proof | Current distinction |
| --- | --- | --- |
| Ordinary video | Pinned native observations and signed MP4 and WebM receipts on the exact worker | Local finalized controls are native parser evidence only; the green branch run covers its existing signed fixtures, not the new boundaries below. |
| Saved WebM without duration metadata | Independently verified timeline, structural completion and typed rejection; compare identical bytes in the legacy and candidate parsers | Small single-track constant-cadence VP9 fallback is not full parity. A valid 3,100,424-byte saved VP9 fixture (5 s) reaches legacy stdin ffprobe with no declared duration, but pinned MediaInfo returns no duration and the green 3fee1d1 baseline returned `media_webm_timeline_budget`. A separate 102,578-byte saved VP8+Opus fixture has two streams and no declared duration in both parsers; the review native helper rejects it and the exact source does not support it. The proposed bounded pipe transports more than 2 MiB without writing a large temporary file; its paired padded/truncated checks still need the exact hosted worker, and do not cover genuine large encoded streams. The finalized remuxes are controls, not fallback evidence. The 10,000-element native cap remains; these are parser results, not a full legacy upload result or live-streaming proof. |
| MP3/Ogg | Real valid inputs, exact native sample counts, typed failure and measured budgets | Separate local proofs include Opus/Vorbis and a representative Ogg-FLAC stream. The Opus-only change raises its byte budget to 25 MiB; the draft locally measured 230 s on a 6,942,212-byte chained fixture and 805 s on a separate 24,297,742-byte case. Exact signed worker and HTTP proof remain outstanding. Vorbis and FLAC retain 4 MiB; the 8,192-page and 16-link limits still apply. Single-link FLAC does not qualify chained or multiplexed audio. |
| Public HTTP byte limit | Authorized loopback declaration/upload fixtures at 26,214,399 and 26,214,400 bytes must reach durable ready with matching source/receipt and materialized object; 26,214,401 must fail the declaration with no grant or PUT | The route enforces 25 MiB for public declarations. Format ceilings (50 MiB audio and 100 MiB video) and the 100 MiB inspector transport limit are separate constraints, not public HTTP acceptance targets. Use valid generated finalized media, existing rate controls and sanitized per-case evidence. |
| Eight-hour duration | Exact 48-frame finalized H.264 fixtures, with real packet clocks at 28,799/28,800/28,801 seconds. Signed worker and durable outcome must agree; no real-time eight-hour test | Local pinned MediaInfo accepts the first two and raises `mediainfo_duration_limit` at 28,801. The runner emits that allowlisted diagnostic; the supervisor logs it and returns `media_decoder_failed` to the spool client without publishing a signed successful result. Verify the actual HTTP failure and no ready or safe variant separately. |
| Resource and scanner limits | Measure CPU, wall time and RSS on the exact worker; prove complete input transport, effective scanner limits and fail-closed limit/timeout. Keep the existing standalone standard scanner test control | Current clean result is not proof of exact internal engine byte coverage. Report observed scanner input bytes and source digest separately; omit the engine byte count if the pinned scanner cannot report it precisely and do not credit it. Preserve existing budgets, definition freshness checks and scanner thresholds. |
| HTTP delivery | Ready asset and real authorized safe PNG delivery with matching descriptor/header/body digest; corrupt asset never promoted | Safe variants are PNG previews, not playable originals. Preserve the existing short-lived grant and no original-inline delivery. |
| PR/release | Exact normal PR/release path selects and tests the production candidate; full existing gate and same-image strict Grype | Experiment selector is push-only. Preserve approvals, gate protections, evidence and known AWS/Azure runner preflights. |
| Preview | Use the already scanned immutable candidate, verify identity, then smoke-test real user surfaces with synthetic data | Current development Compose builds the legacy image; a green experiment does not authorize preview deploy. |

Run fast regressions and local native checks first. Once the candidate fixes
and fixtures are ready, use one combined normal test-branch qualification,
not unrelated or unchanged reruns. Retain bounded sanitized per-case evidence
on failure and success, tied to source commit, exact image, fixture digest,
scanner identity and typed outcome. No pass credit for skipped or unselected
stages.
