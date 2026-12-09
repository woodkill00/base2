#!/usr/bin/env bash
# Isolated hosted benchmark. Never uploads binaries or affects release checks.
set -euo pipefail
umask 077
: "${RUNNER_TEMP:?}" "${GITHUB_RUN_ID:?}" "${GITHUB_RUN_ATTEMPT:?}" "${GITHUB_SHA:?}"
[[ "$(git rev-parse HEAD)" = "$GITHUB_SHA" ]]
[[ -z "$(git status --porcelain)" ]]
root="$PWD"
tool="$root/tools/ffmpeg-reuse-shadow/reuse.py"
build="$root/scripts/ffmpeg-parity/build.sh"
observed="$root/scripts/ffmpeg-parity/observed.sh"
validator="$root/scripts/ffmpeg-parity/parity_validator.py"
scratch="$(mktemp -d "$RUNNER_TEMP/base2-local-ffmpeg.XXXXXX")"
trap 'rm -rf -- "$scratch"' EXIT
chmod 0700 "$scratch"
mkdir -m 0700 "$scratch/cache"
export BASE2_FFMPEG_VARIANT=fontconfig-link-verified BASE2_FFMPEG_RELEASE=9.1
export PYTHONDONTWRITEBYTECODE=1
snapshot() {
  local out=$1 base
  mkdir -p -- "$out"
  bash "$build" "$out" "$scratch/not-used" --prepare-only
  base="$(sed -nE 's/^FROM --platform=linux\/amd64 (alpine:3[.]24[.]4@sha256:[0-9a-f]{64}) AS builder$/\1/p' "$out/Dockerfile.candidate")"
  [[ "$base" = alpine:3.24.4@sha256:0f49f331d9212aff11b932863be4eb01cdf962969aa86dab7d1ee21ac6f5f52b ]]
  # Read the same base's configured main/community catalogs using its native
  # apk, which authenticates the indexes before comparing their exact bytes.
  docker run --rm --platform linux/amd64 --entrypoint /bin/sh "$base" -ec '
    set -o pipefail
    for repo in main community; do
      lookup=$(grep -E "^https?://[^ ]+/v3[.]24/$repo/?$" /etc/apk/repositories)
      test "$(printf "%s\n" "$lookup" | wc -l)" -eq 1
      tmp=$(mktemp -d)
      printf "%s\n" "$lookup" > "$tmp/repos"
      mkdir "$tmp/cache"
      apk --repositories-file "$tmp/repos" --cache-dir "$tmp/cache" -U update >&2
      set -- "$tmp/cache"/*; test "$#" -eq 1 && test -s "$1"
      printf "%s %s\n" "$repo" "$(sha256sum "$1" | cut -d " " -f 1)"
      rm -rf "$tmp"
    done' | python3 -c '
import json, sys
rows = [s.split() for s in sys.stdin if s.strip()]
assert len(rows) == 2 and {n for n, v in rows} == {"main", "community"}
print(json.dumps(dict(rows), sort_keys=True))' > "$out/apk-indexes.json"
  local docker_id buildx_id builder_id
  docker_id="$(docker version --format '{{.Server.Version}}:{{.Server.Arch}}:{{.Client.Version}}')"
  buildx_id="$(docker buildx version)"
  builder_id="$(docker buildx inspect | awk '
    $1=="Name:" && !name { name=$2 }
    $1=="Driver:" && !driver { driver=$2 }
    $1=="BuildKit" && $2=="version:" { kit=$3; ++nodes }
    END {
      if (!name || driver != "docker" || nodes != 1 || !kit) exit 1
      print name ":" driver ":" kit
    }')"
  DOCKER_ID="$docker_id" BUILDX_ID="$buildx_id" BUILDER_ID="$builder_id" \
  SCRIPT_TREE="$(git rev-parse HEAD:scripts/ffmpeg-parity)" \
  ARCH="$(uname -m)" BOOT="$(cat /proc/sys/kernel/random/boot_id)" \
  python3 -c '
import json, os
items = {"docker":"DOCKER_ID","buildx":"BUILDX_ID","builder":"BUILDER_ID",
         "buildScriptTree":"SCRIPT_TREE","arch":"ARCH","boot":"BOOT",
         "run":"GITHUB_RUN_ID","attempt":"GITHUB_RUN_ATTEMPT"}
print(json.dumps({k:os.environ[v] for k,v in items.items()}, sort_keys=True))' > "$out/toolchain.json"
}
runtime() {
  local dir=$1 bin=$2
  bash "$observed" runtime "$dir" -- python3 "$validator" --recipe "$dir/Dockerfile.candidate" \
    --bin-dir "$bin" --encoder-evidence "$dir/candidate-encoder-fixtures.json" \
    --evidence "$dir/codec-parity.json"
}
measure() { date +%s; }
cold_start="$(measure)"
snapshot "$scratch/before"
set +e
python3 "$tool" restore "$scratch/cache" "$scratch/before" "$scratch/cold"
rc=$?
set -e
[[ "$rc" -eq 3 && ! -e "$scratch/cold" ]]
if [[ "${1:-}" = --preflight ]]; then
  echo "Cold miss verified against a real source-authenticated recipe and both signed Alpine indexes."
  exit 0
fi
[[ $# -eq 0 ]]
build_start="$(measure)"
mkdir -m 0700 "$scratch/cold-receipt"
bash "$observed" build "$scratch/cold-receipt" -- \
  timeout --signal=TERM --kill-after=20s 112m bash "$build" "$scratch/cold-receipt" "$scratch/cold"
compile_done="$(measure)"
cmp "$scratch/before/Dockerfile.candidate" "$scratch/cold-receipt/Dockerfile.candidate"
cmp "$scratch/before/signed-sources.sha256" "$scratch/cold-receipt/signed-sources.sha256"
[[ "$(head -n 6 "$scratch/cold-receipt/build-context.sha256")" = "$(cat "$scratch/before/build-context.sha256")" ]]
runtime "$scratch/cold-receipt" "$scratch/cold"
cold_done="$(measure)"
snapshot "$scratch/after"
python3 "$tool" record "$scratch/cache" "$scratch/before" "$scratch/after" "$scratch/cold" \
  "$scratch/cold-receipt/codec-parity.json"
warm_start="$(measure)"
snapshot "$scratch/warm-receipt"
python3 "$tool" restore "$scratch/cache" "$scratch/warm-receipt" "$scratch/warm"
runtime "$scratch/warm-receipt" "$scratch/warm"
warm_done="$(measure)"
python3 - "$scratch/cold-receipt/codec-parity.json" "$scratch/warm-receipt/codec-parity.json" <<'PY'
import json, sys
a,b=[json.load(open(p, encoding="utf-8")) for p in sys.argv[1:]]
assert a["recipeSha256"] == b["recipeSha256"] and a["binaries"] == b["binaries"]
assert a["linkedOriginsSha256"] == b["linkedOriginsSha256"]
PY
# Inject one different digest (not a claim the repository changed), then show
# the already-created cold bundle cannot be restored under those inputs.
python3 - "$scratch/warm-receipt/apk-indexes.json" <<'PY'
import json, pathlib, sys
p=pathlib.Path(sys.argv[1]); rows=json.loads(p.read_bytes())
digest=rows["main"]; rows["main"]=("f" if digest[0] != "f" else "e") + digest[1:]
p.write_text(json.dumps(rows, sort_keys=True) + "\n")
PY
set +e
python3 "$tool" restore "$scratch/cache" "$scratch/warm-receipt" "$scratch/invalidated"
rc=$?
set -e
[[ "$rc" -eq 3 && ! -e "$scratch/invalidated" ]]
printf 'Same runner attempt: cold including source preparation and fresh parity=%ss; cold build step=%ss; warm including reauthentication and fresh parity=%ss; injected index drift=miss.\n' \
 "$((cold_done-cold_start))" "$((compile_done-build_start))" "$((warm_done-warm_start))"
