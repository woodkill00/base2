#!/usr/bin/env bash
# Called only after e2e-isolated-body verified and holds the repo's E2E lock.
set -euo pipefail
umask 077
[[ $# = 1 && "$1" = /* ]] || exit 2
repo="$1"
image="${BASE2_E2E_MEDIA_IMAGE_ID:-}"
[[ "${GITHUB_ACTIONS:-}" == true && "${GITHUB_EVENT_NAME:-}" == push &&
   "${GITHUB_REF:-}" == refs/heads/test/mediainfo &&
   "${GITHUB_RUN_ID:-}" =~ ^[0-9]+$ && "${GITHUB_RUN_ATTEMPT:-}" =~ ^[0-9]+$ &&
   "${GITHUB_SHA:-}" =~ ^[a-f0-9]{40}$ &&
   "$image" =~ ^sha256:[a-f0-9]{64}$ && "$E2E_SITE_PROFILE" == base2-obsidian &&
   "${BASE2_MEDIA_HTTP_DEFINITIONS_VOLUME:-}" == "base2-media-defs-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT-db" &&
   "${BASE2_MEDIA_HTTP_DEFINITIONS_VERSION:-}" =~ ^[1-9][0-9]{0,11}$ &&
   "${BASE2_MEDIA_HTTP_DEFINITIONS_EPOCH:-}" =~ ^[0-9]{1,12}$ ]] || exit 2
[[ "$(git -C "$repo" rev-parse HEAD)" == "$GITHUB_SHA" ]] || exit 2
project="base2-media-http-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT"
out="$RUNNER_TEMP/base2-media-http-evidence"
mkdir -m 700 "$out"
compose=(docker compose -p "$project" -f "$repo/e2e/docker-compose.e2e.yml" -f "$repo/e2e/docker-compose.mediainfo-http.yml")
tag="base2-media-inspector:media-http-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT"
stage=image_identity
tagged=false
booted=false
event() {
  # Only fixed stage names and numeric statuses. Never include payload, keys, HTTP bodies, or raw logs.
  printf '{"schemaVersion":1,"sourceCommit":"%s","imageId":"%s","stage":"%s","exitCode":%s}\n' \
    "$GITHUB_SHA" "$image" "$1" "$2" >> "$out/stages.jsonl"
}
cleanup() {
  local rc=$? cleanup_rc=0
  trap - EXIT INT TERM
  event "$stage" "$rc"
  if [[ "$booted" == true ]]; then
    # Preserve allowlisted state metadata before deleting the isolated stack. No raw logs go to artifacts.
    "${compose[@]}" ps -a --format json | python3 -I -B "$repo/e2e/support/mediainfo_http.py" sanitize-compose \
      > "$out/compose-state.json" || true
    "${compose[@]}" down --volumes --remove-orphans >/dev/null 2>&1 || cleanup_rc=$?
  fi
  if [[ "$tagged" == true ]]; then docker image rm "$tag" >/dev/null 2>&1 || cleanup_rc=1; fi
  event cleanup "$cleanup_rc"
  if (( cleanup_rc != 0 && rc == 0 )); then rc=1; fi
  if (( rc != 0 )); then printf '::error::MediaInfo HTTP qualification failed at %s (exit %s)\n' "$stage" "$rc"; fi
  exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
[[ "$(docker image inspect --format '{{.Id}}' "$image")" == "$image" ]]
event image_identity 0
stage=scanner_wall_clock_preflight
# Verify the scanner sees the original signed bytes on the same frozen volume; real clock only.
defs="$RUNNER_TEMP/base2-media-http-definitions/definition-files.sha256"
# Stream the private 0600 host receipt; never bind-mount or widen its permissions.
# Match the inspector supervisor capabilities so its setpriv child drops to UID/GID 65534.
docker run --rm -i --pull never --network none --read-only --user 0:0 --cap-drop ALL \
  --cap-add SETUID --cap-add SETGID --cap-add SETPCAP --security-opt no-new-privileges \
  --tmpfs /tmp:rw,nosuid,nodev,noexec,size=64m,mode=1777 \
  --volume "$BASE2_MEDIA_HTTP_DEFINITIONS_VOLUME:/var/lib/clamav:ro" \
  --entrypoint /usr/bin/python "$image" -c '
from hashlib import file_digest
from pathlib import Path
import re, sys
from api.services.media_inspector_service import _scanner_health
manifest = sys.stdin.buffer.read(256)
if len(manifest) == 256:
    raise SystemExit("oversized frozen definition digest receipt")
rows = [re.fullmatch(r"([a-f0-9]{64})  ((main|daily|bytecode)\.(cvd|cld))", line)
        for line in manifest.decode("ascii").splitlines()]
if len(rows) != 3 or any(row is None for row in rows) or {row[3] for row in rows} != {"main", "daily", "bytecode"}:
    raise SystemExit("invalid frozen definition digest receipt")
for row in rows:
    with (Path("/var/lib/clamav") / row[2]).open("rb") as stream:
        if file_digest(stream, "sha256").hexdigest() != row[1]:
            raise SystemExit("scanner definition digest did not match the frozen signed input")
health = _scanner_health()
if health["definitionsVersion"] != sys.argv[1]:
    raise SystemExit("scanner used an unexpected definition version")
print(health["definitionsAt"])
' "$BASE2_MEDIA_HTTP_DEFINITIONS_VERSION" < "$defs" > "$out/scanner-date.txt"
scanner_epoch="$(LC_ALL=C date -u -d "$(cat "$out/scanner-date.txt")" +%s)"
[[ "$scanner_epoch" == "$BASE2_MEDIA_HTTP_DEFINITIONS_EPOCH" ]]
event scanner_wall_clock_preflight 0
stage=ephemeral_signing_and_isolated_stack
keys="$(docker run --rm --network none --read-only --cap-drop ALL --security-opt no-new-privileges \
  --entrypoint /usr/bin/python "$image" -c 'import base64; from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey; key=Ed25519PrivateKey.generate(); enc=lambda value:base64.urlsafe_b64encode(value).decode("ascii"); print(enc(key.private_bytes_raw()),enc(key.public_key().public_bytes_raw()))')"
read -r BASE2_MEDIA_HTTP_SIGNING_KEY BASE2_MEDIA_HTTP_VERIFY_KEY extra <<< "$keys"
unset keys
[[ -z "$extra" && "$BASE2_MEDIA_HTTP_SIGNING_KEY" =~ ^[A-Za-z0-9_-]{43}=$ &&
   "$BASE2_MEDIA_HTTP_VERIFY_KEY" =~ ^[A-Za-z0-9_-]{43}=$ ]]
export BASE2_MEDIA_HTTP_SIGNING_KEY BASE2_MEDIA_HTTP_VERIFY_KEY
export BASE2_MEDIA_HTTP_BUILD_IDENTITY="base2-media-inspector:${image#sha256:}"
export BASE2_MEDIA_HTTP_IMAGE_TAG="$tag"
docker tag "$image" "$tag"
tagged=true
# Compose automatically brings in only this explicit spine (Postgres, Redis, migrations, and identity seed).
# Do not start the proxy, visual matrix or unrelated worker images.
booted=true
start_log="$(mktemp "$RUNNER_TEMP/base2-media-http-start.XXXXXX")"
if "${compose[@]}" up -d --build --wait --wait-timeout 240 api celery-content-worker celery-beat > "$start_log" 2>&1; then
  rm -f -- "$start_log"
else
  start_rc=$?
  # Limit public evidence to controlled categories. Do not upload raw Compose/build output.
  failure=compose_start_failed
  if grep -qiE 'toomanyrequests|429 Too Many Requests|rate exceeded' "$start_log"; then failure=registry_rate_limited
  elif grep -qiE 'no space left on device' "$start_log"; then failure=runner_disk_full
  elif grep -qiE 'port is already allocated|address already in use' "$start_log"; then failure=loopback_port_conflict
  elif grep -qiE 'unhealthy|wait timeout|did not complete successfully' "$start_log"; then failure=service_readiness_failed
  fi
  rm -f -- "$start_log"
  printf '{"stage":"ephemeral_signing_and_isolated_stack","failure":"%s","exitCode":%s}\n' "$failure" "$start_rc" > "$out/start-failure.json"
  exit "$start_rc"
fi
event ephemeral_signing_and_isolated_stack 0
stage=exact_running_image_and_producer_uid
cid="$("${compose[@]}" ps -q media-inspector)"
[[ "$cid" =~ ^[a-f0-9]{64}$ && "$(docker inspect --format '{{.Image}}' "$cid")" == "$image" ]]
[[ "$("${compose[@]}" exec -T celery-content-worker id -u)" == 1000 &&
   "$("${compose[@]}" exec -T celery-content-worker id -g)" == 1000 ]]
event exact_running_image_and_producer_uid 0
stage=http_and_durable_worker_results
python3 -I -B "$repo/e2e/support/mediainfo_http.py" exercise \
  "$repo" "$project" "$E2E_API_PORT" "$image" "$GITHUB_SHA" "$out/http.jsonl"
stage=complete
