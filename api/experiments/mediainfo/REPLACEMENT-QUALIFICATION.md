# MediaInfo replacement qualification

The experiment's push Security result qualifies the scoped worker, not a
production replacement. Keep the legacy PR/release/preview path unchanged
until all rows below have matching evidence from the exact candidate. Do not
change upload policy or use an FFmpeg fallback to turn the experiment green.

| Area | Prerelease proof | Current distinction |
| --- | --- | --- |
| Ordinary video | Pinned native observations and signed MP4 and WebM upload receipts | Synthetic finalized VP9 native MIME, size, and duration verified; new signed WebM fixture awaits the hosted candidate image |
| Saved WebM without duration metadata | Structurally complete same bytes, independently defensible timeline bound, typed partial-element rejection | Native test verified six matching encoded packets and 600 ms across paired finalized/saved variants; structural reader prototype rejects partial cuts. Candidate fallback is saved single-track, constant-cadence VP9 only. Not a live-streaming feature. |
| MP3/Ogg | Use real valid fixtures, both normal and near existing policy ceilings, and fail closed on corrupt inputs | Native large Opus/Vorbis, near-50 MiB optimized Opus, and one representative Ogg-FLAC decode verified separately. Absolute byte and page limits are independent of duration; single-link FLAC proof does not cover chained/multiplexed audio. |
| Resource and scanner limits | Record CPU/wall/RSS per format on the exact worker; scanner must not return clean for skipped or limited files | Both per-format maxima and complete signed malware scan are still required; do not weaken existing budgets. |
| HTTP behavior | Accepted ready asset, real authorized safe PNG delivery with matching descriptor/header/body digest, corrupt asset never promoted | Safe variants are PNG previews, not playable original files. Use the existing short-lived grant and no original-inline delivery. |
| PR/release | Exact normal PR/release path selects and tests the production candidate; full existing gate and same-image strict Grype | Experiment selector is currently push-only. Preserve all protections, evidence and known AWS/Azure runner preflight paths. |
| Preview | Pull or load the already scanned immutable candidate, verify identity, then smoke-test real user surfaces with synthetic data | Current development Compose builds the legacy image; a clean experiment does not authorize a preview deploy. |

Use fast regressions and local native evidence first. Retain sanitized typed
failure causes and fixture/receipt identities. Schedule one combined hosted
qualification when scope and evidence are ready; do not repeat an unchanged
run. No pass credit for a skipped or unselected stage.
