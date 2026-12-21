#!/usr/bin/env bash
# Normal private FreshClam transfer, admitted before the expensive inspector build.
set -euo pipefail
umask 077
[[ $# = 1 && "${GITHUB_ACTIONS:-}" == true && "${GITHUB_EVENT_NAME:-}" == push &&
   "${GITHUB_REF:-}" == refs/heads/test/mediainfo && "${GITHUB_RUN_ID:-}" =~ ^[0-9]+$ &&
   "${GITHUB_RUN_ATTEMPT:-}" =~ ^[0-9]+$ && "${GITHUB_SHA:-}" =~ ^[a-f0-9]{40}$ ]] || exit 2
case "$1" in prepare|cleanup) ;; *) exit 2 ;; esac
name="base2-media-defs-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT"
volume="$name-db"
network="$name-egress"
lease="$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT"
out="$RUNNER_TEMP/base2-media-http-definitions"
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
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
  [[ -f "$out/owned-volume" && "$(cat "$out/owned-volume")" == "$lease" ]] || exit 0
  rc=0
  cleanup || rc=$?
  printf '{"sourceCommit":"%s","stage":"signed_definitions_cleanup","exitCode":%s}\n' "$GITHUB_SHA" "$rc" > "$out/cleanup.json"
  exit "$rc"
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
d volume create --label "$label=$lease" "$volume" >/dev/null
printf '%s\n' "$lease" > "$out/owned-volume"
created=true
d network create --driver bridge --label "$label=$lease" "$network" >/dev/null
d run -d --name "$name" --label "$label=$lease" --platform linux/amd64 --network "$network" --user 100:101 \
  --read-only --cap-drop ALL --security-opt no-new-privileges --pids-limit 32 --memory 1024m --cpus 0.25 \
  --tmpfs /tmp:rw,nosuid,nodev,noexec,size=32m --tmpfs /run:rw,nosuid,nodev,noexec,size=8m \
  --volume "$volume:/var/lib/clamav" --volume "$root/api/config/freshclam.conf:/etc/clamav/freshclam-base2.conf:ro" \
  --volume "$root/api/scripts/clamav_updater_health.sh:/usr/local/bin/base2-clamav-health:ro" \
  --entrypoint /usr/bin/freshclam "$updater" --daemon --foreground --stdout --checks=24 --user=clamav \
  --config-file=/etc/clamav/freshclam-base2.conf >/dev/null
stage=definitions_signed_freshness
deadline=$((SECONDS + 420))
while ! d exec --user 100:101 "$name" /bin/sh /usr/local/bin/base2-clamav-health >/dev/null 2>&1; do
  if [[ "$(d inspect --format '{{.State.Running}}' "$name")" != true ]]; then
    # Classify only fixed categories; raw updater output is not exported.
    native_log="$(d logs --tail 40 "$name" 2>&1 || true)"
    case "$native_log" in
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
stage=definitions_frozen_digest
# This read-only verifier has no egress and does not modify the three signed files.
d run --rm --platform linux/amd64 --pull never --network none --read-only --cap-drop ALL \
  --security-opt no-new-privileges --user 100:101 --memory 1024m --pids-limit 16 \
  --volume "$volume:/var/lib/clamav:ro" --entrypoint /bin/sh "$updater" -ec '
    cd /var/lib/clamav
    for stem in main daily bytecode; do
      for suffix in cld cvd; do
        file="$stem.$suffix"
        if test -s "$file"; then
          sigtool --info "$file" | grep -Fqx "Verification OK."
          sha256sum "$file"
          break
        fi
      done
    done
  ' > "$out/definition-files.sha256"
python3 -I -B - "$out/definition-files.sha256" <<'PY'
from pathlib import Path
import re, sys
rows = [re.fullmatch(r"([a-f0-9]{64})  ((main|daily|bytecode)\.(cvd|cld))", line)
        for line in Path(sys.argv[1]).read_text().splitlines()]
if len(rows) != 3 or any(row is None for row in rows) or {row[3] for row in rows} != {"main", "daily", "bytecode"}:
    raise SystemExit("invalid frozen definition digest receipt")
PY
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
while read -r digest file; do
  d run --rm --platform linux/amd64 --pull never --network none --read-only --cap-drop ALL \
    --security-opt no-new-privileges --user 65534:65534 --memory 64m --pids-limit 8 \
    --volume "$volume:/var/lib/clamav:ro" --entrypoint /bin/sh "$updater" \
    -ec 'test -s "/var/lib/clamav/$1"; head -c 1 "/var/lib/clamav/$1" >/dev/null' sh "$file"
done < "$out/definition-files.sha256"
printf 'BASE2_MEDIA_HTTP_DEFINITIONS_VOLUME=%s\n' "$volume" >> "$GITHUB_ENV"
printf 'BASE2_MEDIA_HTTP_DEFINITIONS_VERSION=%s\n' "$version" >> "$GITHUB_ENV"
printf 'BASE2_MEDIA_HTTP_DEFINITIONS_EPOCH=%s\n' "$epoch" >> "$GITHUB_ENV"
stage=definitions_snapshot_ready
ready=true
