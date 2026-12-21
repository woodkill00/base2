#!/usr/bin/env bash
set -euo pipefail
umask 077
[[ $# == 1 && "$1" == /* ]] || exit 2
out="$1"
dir="$(cd -- "$(dirname -- "$0")" && pwd)"
image="$BASE2_INSPECTOR_IMAGE_ID"; commit="$GITHUB_SHA"; transport="$DIAG_TRANSPORT_SHA256"
[[ "$image" =~ ^sha256:[a-f0-9]{64}$ && "$commit" =~ ^[a-f0-9]{40}$ && "$transport" =~ ^[a-f0-9]{64}$ &&
   "$GITHUB_RUN_ID" =~ ^[0-9]+$ && "$GITHUB_RUN_ATTEMPT" =~ ^[0-9]+$ &&
   "$BASE2_MEDIA_HTTP_DEFINITIONS_VERSION" =~ ^[0-9]{1,12}$ ]] || exit 2
[[ "$(git -C "$GITHUB_WORKSPACE" rev-parse HEAD)" == "$commit" &&
   "$(cat "$GITHUB_WORKSPACE/media-inspector-image-id.txt")" == "$image" &&
   "$(timeout 10s docker image inspect --format '{{.Id}}' "$image")" == "$image" ]] || exit 2
lease="$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT"
volume="$BASE2_MEDIA_HTTP_DEFINITIONS_VOLUME"
[[ "$volume" == "base2-media-defs-$lease-db" &&
   "$(timeout 10s docker volume inspect --format '{{index .Labels "org.base2.ci.media-definitions"}}' "$volume")" == "$lease" &&
   -z "$(timeout 10s docker ps -q --filter "volume=$volume")" ]] || exit 2
fresh="$RUNNER_TEMP/base2-media-http-definitions/definition-files.sha256"
baked="$dir/baked-definitions.sha256"
fixture="$GITHUB_WORKSPACE/api/experiments/mediainfo/fixtures/rot90-synthetic.mp4"
for f in "$dir/transport.py" "$baked" "$fresh" "$fixture"; do [[ -f "$f" && ! -L "$f" ]] || exit 2; done
[[ "$(sha256sum "$dir/transport.py" | cut -d' ' -f1)" == "$transport" &&
   "$(wc -c < "$baked")" -le 256 && "$(wc -c < "$fresh")" -le 256 ]] || exit 2
mkdir -m 0700 "$out"
tmp="$(mktemp -d "$RUNNER_TEMP/base2-scan-diagnostic.XXXXXXXX")"
name=none
label="org.base2.ci.scanner-diagnostic"
owner="$(basename -- "$tmp")"
retire() {
  if [[ "$name" != none && "$(timeout 10s docker container inspect --format '{{index .Config.Labels "org.base2.ci.scanner-diagnostic"}}' "$name" 2>/dev/null || true)" == "$owner" ]]; then
    timeout 10s docker rm -f "$name" >/dev/null 2>&1 || true
  fi
}
trap 'retire; rm -f -- "$tmp/raw" "$tmp/sidecars" "$tmp/proof"; rmdir -- "$tmp"' EXIT
updater='docker.io/clamav/clamav@sha256:1fdfd24c6f0a0fb60788481487459a6d4eda8a9b448641594e04db8410d34422'
name="base2-detached-proof-$lease-$(basename -- "$tmp")"
if ! (ulimit -f 8; timeout --signal=TERM --kill-after=3s 24s docker run --rm -i --name "$name" \
    --label "$label=$owner" --pull never --platform linux/amd64 --network none --read-only --user 100:101 \
    --cap-drop ALL --security-opt no-new-privileges --pids-limit 8 --memory 1024m --cpus 0.25 \
    --mount "type=volume,src=$volume,dst=/var/lib/clamav,readonly,volume-nocopy" \
    --mount "type=bind,src=$dir/prove_detached.sh,dst=/prove-detached.sh,readonly" \
    --entrypoint /bin/sh "$updater" /prove-detached.sh "$BASE2_MEDIA_HTTP_DEFINITIONS_VERSION" "$BASE2_MEDIA_HTTP_DEFINITIONS_EPOCH") < "$fresh" > "$tmp/sidecars" 2>/dev/null; then
  printf '%s\\n' 'definitions_detached_unproven'
  exit 1
fi
retire
name=none
listed="$(timeout 10s docker ps -aq --filter "volume=$volume")" || exit 2
[[ -z "$listed" && "$(wc -c < "$tmp/sidecars")" -le 512 ]] || exit 2
{ cat "$fresh"; printf '%s\\n' '---detached---'; cat "$tmp/sidecars"; } > "$tmp/proof"
failed=0
for mode in fresh; do
  extra=(); manifest="$baked"; serial="-"
  if [[ "$mode" == fresh ]]; then
    extra=(--mount "type=volume,src=$volume,dst=/var/lib/clamav,readonly,volume-nocopy")
    manifest="$fresh"; serial="$BASE2_MEDIA_HTTP_DEFINITIONS_VERSION"
  fi
  name="base2-scan-diagnostic-$lease-$(basename -- "$tmp")-$mode"
  rc=0
  (ulimit -f 16; timeout --signal=TERM --kill-after=5s 125s docker run --rm -i --name "$name" --label "$label=$owner" --pull never --platform linux/amd64 \
    --network none --cgroupns private --ipc=private --user 0:0 --read-only --cap-drop ALL --cap-add SETUID --cap-add SETGID --cap-add SETPCAP \
    --security-opt no-new-privileges --pids-limit 16 --memory 1536m --memory-swap 1536m --cpus 0.75 \
    --tmpfs /tmp:rw,nosuid,nodev,noexec,size=64m \
    --tmpfs /var/lib/base2/media-inspector:rw,nosuid,nodev,noexec,size=128m \
    --mount "type=bind,src=$fixture,dst=/diagnostic-fixture.mp4,readonly" \
    --mount "type=bind,src=$dir/transport.py,dst=/diagnostic-transport.py,readonly" \
    --mount "type=bind,src=$dir/probe.py,dst=/diagnostic-probe.py,readonly" \
    --mount "type=bind,src=$dir/frozen_bundle.py,dst=/diagnostic-frozen-bundle.py,readonly" \
    "${extra[@]}" --entrypoint /usr/bin/python "$image" -I -B /diagnostic-probe.py \
    "$mode" "$image" "$commit" "$transport" "$serial" compare-fresh \
    ) < "$tmp/proof" > "$tmp/raw" 2>/dev/null || rc=$?
  retire
  name=none
  python3 -B "$dir/projector.py" "$tmp/raw" "$rc" "$mode" "$image" "$commit" "$transport" "$manifest" "$serial" \
    "$out/$mode.json" || failed=1
  rm -f -- "$tmp/raw"
done
exit "$failed"
