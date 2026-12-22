#!/usr/bin/env bash
# Normal private FreshClam transfer, admitted before the expensive inspector build.
set -euo pipefail
umask 077
[[ $# = 1 && "${GITHUB_ACTIONS:-}" == true && "${GITHUB_RUN_ID:-}" =~ ^[0-9]+$ &&
   "${GITHUB_RUN_ATTEMPT:-}" =~ ^[0-9]+$ && "${GITHUB_SHA:-}" =~ ^[a-f0-9]{40}$ ]] || exit 2
case "$1" in prepare|cleanup) ;; *) exit 2 ;; esac
name="base2-media-defs-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT"
volume="$name-db"
network="$name-egress"
lease="$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT"
out="$RUNNER_TEMP/base2-media-http-definitions"
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
route_status=0
python3 -I -B "$root/scripts/python/media_inspector_ci_route.py" require --repo "$root" || route_status=$?
# Never prepare or touch new resources on an unbound route. Cleanup still retires
# resources with this exact attempt's existing ownership receipt and labels;
# a route failure remains red and cannot conceal an owned-resource cleanup.
if [[ "$1" == prepare && "$route_status" != 0 ]]; then exit "$route_status"; fi
readonly updater='clamav/clamav@sha256:1fdfd24c6f0a0fb60788481487459a6d4eda8a9b448641594e04db8410d34422'
readonly label='org.base2.ci.media-definitions'
d() { timeout --signal=TERM --kill-after=5s 30s docker "$@"; }
owned() {
  local format="{{index .Labels \"$label\"}}"
  if [[ "$1" == container ]]; then format="{{index .Config.Labels \"$label\"}}"; fi
  [[ "$(d "$1" inspect --format "$format" "$2" 2>/dev/null || true)" == "$lease" ]]
}
cleanup() {
  local rc=0 keep="${1:-false}"
  if owned container "$name"; then d rm -f "$name" >/dev/null 2>&1 || rc=1; fi
  if owned network "$network"; then d network rm "$network" >/dev/null 2>&1 || rc=1; fi
  if [[ "$keep" != true ]] && owned volume "$volume"; then d volume rm "$volume" >/dev/null 2>&1 || rc=1; fi
  return "$rc"
}
if [[ "$1" == cleanup ]]; then
  [[ -f "$out/owned-volume" && "$(cat "$out/owned-volume")" == "$lease" ]] || exit "$route_status"
  rc=0
  cleanup || rc=$?
  printf '{"sourceCommit":"%s","stage":"signed_definitions_cleanup","exitCode":%s}\n' "$GITHUB_SHA" "$rc" > "$out/cleanup.json"
  if (( rc != 0 )); then exit "$rc"; fi
  exit "$route_status"
fi
mkdir -m 700 "$out"
stage=definitions_startup
ready=false
version=0
epoch=0
age=0
created=false
finish() {
  local rc=$? cleanup_rc=0
  trap - EXIT HUP INT TERM
  if [[ "$created" == true ]]; then cleanup "$ready" || cleanup_rc=$?; fi
  if (( cleanup_rc != 0 && rc == 0 )); then rc=1; fi
  printf '{"sourceCommit":"%s","stage":"%s","exitCode":%s,"ready":%s,"updaterEngine":"1.5.4","definitionVersion":%s,"definitionEpoch":%s,"ageSeconds":%s,"cleanupExitCode":%s}\n' \
    "$GITHUB_SHA" "$stage" "$rc" "$ready" "$version" "$epoch" "$age" "$cleanup_rc" > "$out/status.json"
  cat "$out/status.json"
  exit "$rc"
}
trap finish EXIT
trap 'exit 130' INT
trap 'exit 143' HUP TERM
if d volume inspect "$volume" >/dev/null 2>&1 || d network inspect "$network" >/dev/null 2>&1 ||
   d container inspect "$name" >/dev/null 2>&1; then
  stage=definitions_name_collision
  exit 1
fi
# Keep the stock production FreshClam config immutable. A private qualification
# copy disables scripted deltas so the fresh empty volume receives full CVDs
# with detached signatures, rather than a locally reconstructed CLD.
stage=definitions_qualification_config
qualification_config="$out/qualification-freshclam.conf"
readonly qualification_sha='4963dcbc7d93aecf824c2b748d29ef2c2ca145f9ba2d81cc941039e3625b8ea7'
python3 -I -B "$root/scripts/python/mediainfo_qualification_definitions.py" config \
  "$root/api/config/freshclam.conf" "$qualification_config" "$out/qualification-config.json"
stage=definitions_detached_helper_pin
detached_proof="$root/.github/tools/mediainfo-scanner-diagnostic/prove_detached.sh"
readonly detached_proof_sha='6e7f9a813f267a4d1e92e0f810e4a05443ed1dba1b1892ea7d02cf082b33b2cf'
[[ -f "$detached_proof" && ! -L "$detached_proof" ]]
printf '%s  %s\n' "$detached_proof_sha" "$detached_proof" | sha256sum --check --status
stage=definitions_startup
d volume create --label "$label=$lease" "$volume" >/dev/null
printf '%s\n' "$lease" > "$out/owned-volume"
created=true
d network create --driver bridge --label "$label=$lease" "$network" >/dev/null
d run -d --name "$name" --label "$label=$lease" --platform linux/amd64 --network "$network" --user 100:101 \
  --read-only --cap-drop ALL --security-opt no-new-privileges --pids-limit 32 --memory 1024m --cpus 0.25 \
  --tmpfs /tmp:rw,nosuid,nodev,noexec,size=32m --tmpfs /run:rw,nosuid,nodev,noexec,size=8m \
  --volume "$volume:/var/lib/clamav" \
  --mount "type=bind,src=$qualification_config,dst=/etc/clamav/freshclam-base2.conf,readonly" \
  --volume "$root/api/scripts/clamav_updater_health.sh:/usr/local/bin/base2-clamav-health:ro" \
  --entrypoint /bin/sh "$updater" -ec '
    path=/etc/clamav/freshclam-base2.conf
    test -f "$path"
    test ! -L "$path"
    if test "$(sha256sum "$path")" != "$1  $path"; then
      printf "%s\n" "qualification config digest mismatch" >&2
      exit 2
    fi
    shift
    exec /usr/bin/freshclam "$@"
  ' sh "$qualification_sha" --daemon --foreground --stdout --checks=24 --user=clamav \
  --config-file=/etc/clamav/freshclam-base2.conf >/dev/null
stage=definitions_signed_freshness
deadline=$((SECONDS + 420))
while ! d exec --user 100:101 "$name" /bin/sh /usr/local/bin/base2-clamav-health >/dev/null 2>&1; do
  if [[ "$(d inspect --format '{{.State.Running}}' "$name")" != true ]]; then
    # Classify only fixed categories; raw updater output is not exported.
    native_log="$(d logs --tail 40 "$name" 2>&1 || true)"
    case "$native_log" in
      *'qualification config digest mismatch'*) stage=definitions_qualification_config_mount ;;
      *403*|*429*) stage=definitions_official_feed_denied_or_limited ;;
      *resolv*|*timed\ out*|*timeout*|*Connection\ refused*) stage=definitions_feed_transport ;;
      *certificate*|*signature*|*verification*) stage=definitions_signature_or_certificate ;;
      *) stage=definitions_daemon_exit ;;
    esac
    exit 1
  fi
  if (( SECONDS >= deadline )); then stage=definitions_readiness_timeout; exit 1; fi
  sleep 5
done
stage=definitions_updater_native_version_command
identity="$(d exec --user 100:101 "$name" /usr/bin/clamscan --database=/var/lib/clamav --version)"
# The digest-pinned official updater is 1.5.4. The inspected worker is independently 1.5.5.
stage=definitions_updater_native_version_format
[[ "$identity" =~ ^ClamAV\ 1\.5\.4/([0-9]{1,12})/(.{10,80})$ ]]
version="${BASH_REMATCH[1]}"
date_text="${BASH_REMATCH[2]}"
stage=definitions_signed_date_parse
epoch="$(LC_ALL=C date -u -d "$date_text" +%s)"
stage=definitions_signed_date_age
age="$(( $(date -u +%s) - epoch ))"
[[ "$epoch" =~ ^[0-9]+$ && "$age" -ge -300 && "$age" -le 86400 ]]
# Retire the only writer before the test attaches the signed volume read-only.
stage=definitions_retire_writer
d rm -f "$name" >/dev/null
d network rm "$network" >/dev/null
stage=definitions_frozen_detached_proof
# One bounded, egress-free, read-only native proof on the frozen snapshot.
# This lane requires all three CVDs and regular version-matched detached
# sidecars. No CLD fallback, unsigned file, skipped verification or extra writer.
d run --rm --platform linux/amd64 --pull never --network none --read-only --cap-drop ALL \
  --security-opt no-new-privileges --user 100:101 --memory 1024m --pids-limit 16 \
  --volume "$volume:/var/lib/clamav:ro" \
  --mount "type=bind,src=$detached_proof,dst=/qualification-detached.sh,readonly" \
  --entrypoint /bin/sh "$updater" -ec '
    export LC_ALL=C TZ=UTC
    cd /var/lib/clamav
    test -f /usr/bin/sigtool
    test ! -L /usr/bin/sigtool
    test -x /usr/bin/sigtool
    test "$(sha256sum /qualification-detached.sh)" = "$3  /qualification-detached.sh"
    manifest="$(
      set -e
      for stem in main daily bytecode; do
        file="$stem.cvd"
        test -s "$file" || exit 1
        test -f "$file" || exit 1
        test ! -L "$file" || exit 1
        test "$(stat -c %s "$file")" -le 134217728 || exit 1
        test ! -e "$stem.cld" || exit 1
        test ! -L "$stem.cld" || exit 1
        version="$(head -c 512 "$file" | cut -d: -f3)"
        case "$version" in ""|*[!0-9]*) exit 1;; esac
        test "${#version}" -le 12 || exit 1
        side="$stem-$version.cvd.sign"
        test -s "$side" || exit 1
        test -f "$side" || exit 1
        test ! -L "$side" || exit 1
        test "$(stat -c %s "$side")" -le 65536 || exit 1
        sha256sum "$file" || exit 1
      done
    )"
    # Exact pinned helper checks real-clock version/epoch/freshness, CVD SHA
    # and native FIPS-limits signature verification, and emits sidecar digests.
    sides="$(printf "%s\n" "$manifest" | /bin/sh /qualification-detached.sh "$1" "$2")"
    printf "%s\n%s\n" "$manifest" "$sides"
  ' sh "$version" "$epoch" "$detached_proof_sha" > "$out/definition-snapshot.sha256"
stage=definitions_frozen_receipt
python3 -I -B "$root/scripts/python/mediainfo_qualification_definitions.py" split \
  "$out/definition-snapshot.sha256" "$out/definition-files.sha256" "$out/definition-sidecars.sha256"
# Optional inventory diagnosis; existing signed-file and required HTTP checks
# remain authoritative. Keep names private and never modify the frozen volume.
diag="$root/.github/tools/mediainfo-scanner-diagnostic"
if inventory_result="$(
  d run --rm --platform linux/amd64 --pull never --network none --read-only --cap-drop ALL \
    --security-opt no-new-privileges --user 100:101 --memory 64m --pids-limit 8 \
    --volume "$volume:/var/lib/clamav:ro" \
    --mount "type=bind,src=$diag/inventory_producer.sh,dst=/inventory.sh,readonly" \
    --entrypoint /bin/sh "$updater" /inventory.sh /var/lib/clamav 2>/dev/null |
    python3 -I -B -c 'import runpy,sys; sys.path.insert(0,sys.argv.pop(1)); runpy.run_module("inventory_preflight",run_name="__main__")' \
      "$diag" "$out/definition-files.sha256"
)"; then
  printf '%s\\n' 'Optional definitions inventory preflight: passed'
  printf '%s\n' "$lease" > "$out/optional-inventory-lease" || true
else
  case "$inventory_result" in
    definitions_manifest_format|definitions_directory_unreadable|definitions_unexpected_entry|definitions_entry_not_regular|definitions_file_unreadable) ;;
    *) inventory_result=definitions_inventory_unavailable ;;
  esac
  printf '::warning::Optional definitions inventory preflight: %s\\n' "$inventory_result"
fi
stage=definitions_decoder_uid_readable
# The production scanner child is 65534:65534 even though the updater is 100:101.
# Fail before the image build if the exact files cannot be opened by that identity.
cat "$out/definition-files.sha256" "$out/definition-sidecars.sha256" |
  d run --rm -i --platform linux/amd64 --pull never --network none --read-only --cap-drop ALL \
    --security-opt no-new-privileges --user 65534:65534 --memory 64m --pids-limit 8 \
    --volume "$volume:/var/lib/clamav:ro" --entrypoint /bin/sh "$updater" -ec '
    count=0
    while read -r digest file; do
      case "$file" in ""|*[!A-Za-z0-9_.-]*) exit 1;; esac
      test -s "/var/lib/clamav/$file"
      test -f "/var/lib/clamav/$file"
      test ! -L "/var/lib/clamav/$file"
      head -c 1 "/var/lib/clamav/$file" >/dev/null
      count=$((count+1))
    done
    test "$count" = 6
  '
printf 'BASE2_MEDIA_HTTP_DEFINITIONS_VOLUME=%s\n' "$volume" >> "$GITHUB_ENV"
printf 'BASE2_MEDIA_HTTP_DEFINITIONS_VERSION=%s\n' "$version" >> "$GITHUB_ENV"
printf 'BASE2_MEDIA_HTTP_DEFINITIONS_EPOCH=%s\n' "$epoch" >> "$GITHUB_ENV"
stage=definitions_snapshot_ready
ready=true
