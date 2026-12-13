#!/usr/bin/env bash
set -euo pipefail

stage="argument-validation"
trap 'code=$?; printf "full-preview-stage-failed:%s exit=%s\n" "$stage" "$code" >&2' ERR

fail_stage() {
  local code="$1"
  printf 'full-preview-stage-failed:%s exit=%s\n' "$stage" "$code" >&2
  exit "$code"
}

if [[ "$#" -ne 5 && "$#" -ne 6 && "$#" -ne 8 ]]; then
  echo "usage: full-preview-remote.sh <domain> <project> <commit> <archive-sha256> <owner-cidr> [mode [site-profile profile-sha256]]" >&2
  fail_stage 2
fi

domain="$1"
project="$2"
source_commit="$3"
archive_sha256="$4"
owner_cidr="$5"
preview_mode="${6:-full}"
site_profile="${7-base2-obsidian}"
profile_digest="${8-}"
[[ "$site_profile" == base2-obsidian || "$site_profile" == ember-studio ]] || fail_stage 2
if [[ "$#" -eq 8 ]]; then
  [[ "$profile_digest" =~ ^[0-9a-f]{64}$ ]] || fail_stage 2
fi
[[ "$preview_mode" == full || "$preview_mode" == restricted ]] || fail_stage 2
# Shared host lock with the evidence manager. Managed scopes require fenced writes.
if [[ ! /proc/self/fd/9 -ef /run/base2-preview-mutation.lock ]]; then
  exec 9>>/run/base2-preview-mutation.lock
fi
flock -n 9 || fail_stage 75
[[ ! -e /etc/preview-evidence/managed && ! -L /etc/preview-evidence/managed ]] || fail_stage 75
repo_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../../.." && pwd)"
if [[ -n "$profile_digest" ]]; then
  profile_path="$repo_root/site_profiles/$site_profile.json"
  [[ -f "$profile_path" && ! -L "$profile_path" ]] || fail_stage 2
  printf '%s  %s\n' "$profile_digest" "$profile_path" | sha256sum -c - >/dev/null || fail_stage 2
fi
# Compose prioritizes exported variables over --env-file.
export SITE_PROFILE="$site_profile"
env_file="/run/base2-full-preview.env"
operator_auth="/run/base2-operator.htpasswd"
flower_auth="/run/base2-flower.htpasswd"
django_username="/run/base2-django.username"
django_email="/run/base2-django.email"
django_password="/run/base2-django.password"
pgadmin_email="/run/base2-pgadmin.email"
pgadmin_password="/run/base2-pgadmin.password"
inspector_private_pem="/run/base2-media-inspector.pem"
compose_file="$repo_root/development.docker.yml"

cleanup_private_inputs() {
  rm -f -- "$inspector_private_pem" /run/base2-owner.json
}
trap cleanup_private_inputs EXIT

[[ "$domain" =~ ^[a-z0-9][a-z0-9.-]+\.[a-z]{2,63}$ ]] || fail_stage 2
[[ "$project" =~ ^[a-z0-9][a-z0-9-]{6,62}$ ]] || fail_stage 2
[[ "$source_commit" =~ ^[0-9a-f]{40}$ ]] || fail_stage 2
[[ "$archive_sha256" =~ ^[0-9a-f]{64}$ ]] || fail_stage 2
stage="host-prerequisites"; printf 'full-preview-stage:%s\n' "$stage" >&2
for tool in python3 openssl systemctl fallocate swapon mkswap base64 awk stat; do
  command -v "$tool" >/dev/null 2>&1 || fail_stage 127
done
stage="private-inputs"; printf 'full-preview-stage:%s\n' "$stage" >&2
for private_input in "$operator_auth" "$flower_auth" "$django_username" "$django_email" "$django_password" "$pgadmin_email" "$pgadmin_password"; do
  [[ -f "$private_input" && ! -L "$private_input" ]] || fail_stage 2
  chmod 600 "$private_input"
done

export DEBIAN_FRONTEND=noninteractive
stage="cloud-init-wait"; printf 'full-preview-stage:%s\n' "$stage" >&2
if command -v cloud-init >/dev/null 2>&1; then cloud-init status --wait >/dev/null; fi
stage="docker-install"; printf 'full-preview-stage:%s\n' "$stage" >&2
if ! command -v docker >/dev/null 2>&1 || ! docker compose version >/dev/null 2>&1; then
  apt-get update -qq
  apt-get install -y -qq ca-certificates curl docker.io docker-compose-v2
fi
stage="docker-start"; printf 'full-preview-stage:%s\n' "$stage" >&2
systemctl enable --now docker >/dev/null

# The fixed 4 GiB preview profile intentionally keeps provider cost low, while
# the isolated ClamAV process may briefly need close to 1 GiB in addition to the
# application stack.  Give only this disposable host bounded encrypted-at-rest
# backing storage so the kernel does not kill a scanner process under that
# transient peak.  The file disappears with the lease-owned droplet and is not
# made persistent across boots.
stage="swap-admission"; printf 'full-preview-stage:%s\n' "$stage" >&2
swap_file="/swapfile"
if [[ -e "$swap_file" || -L "$swap_file" ]]; then
  [[ -f "$swap_file" && ! -L "$swap_file" ]] || fail_stage 4
else
  fallocate -l 2G "$swap_file"
fi
chown root:root "$swap_file"
chmod 600 "$swap_file"
swap_size="$(stat -c '%s' "$swap_file")"
[[ "$swap_size" -eq 2147483648 ]] || fail_stage 4
if ! swapon --noheadings --show=NAME | grep -Fxq "$swap_file"; then
  mkswap "$swap_file" >/dev/null
  swapon "$swap_file"
fi
swapon --noheadings --show=NAME | grep -Fxq "$swap_file" || fail_stage 4
unset swap_file swap_size

stage="env-render"; printf 'full-preview-stage:%s\n' "$stage" >&2
google_args=()
if [[ -e /run/base2-google-client-id || -L /run/base2-google-client-id ]]; then
  google_args=(--google-client-id-file /run/base2-google-client-id)
fi
(
  cd "$repo_root"
  python3 -m digital_ocean.scripts.python.render_full_preview_env \
    --source .env.example --target "$env_file" --site-profile "$site_profile" \
    --domain "$domain" --project "$project" --owner-cidr "$owner_cidr" \
    --operator-basic-auth-file "$operator_auth" --flower-basic-auth-file "$flower_auth" \
    --django-username-file "$django_username" --django-email-file "$django_email" \
    --django-password-file "$django_password" --pgadmin-email-file "$pgadmin_email" \
    --pgadmin-password-file "$pgadmin_password" "${google_args[@]}" >/dev/null
)
chmod 600 "$env_file"
if [[ -e /run/base2-mail-trial.json ]]; then
  (
    cd "$repo_root"
    python3 -m digital_ocean.scripts.python.mail_trial_config \
      --input /run/base2-mail-trial.json --env-file "$env_file" \
      --state-root /run/base2-mail-trial --domain "$domain" >/dev/null
  )
fi
printf 'BASE2_PREVIEW_MODE=%s\n' "$preview_mode" >>"$env_file"
rm -f -- "$operator_auth" "$flower_auth" "$django_username" "$django_email" "$django_password" "$pgadmin_email" "$pgadmin_password"

stage="media-inspector-attestation"; printf 'full-preview-stage:%s\n' "$stage" >&2
umask 077
openssl genpkey -algorithm ED25519 -out "$inspector_private_pem" >/dev/null 2>&1
inspector_signing_key="$(openssl pkey -in "$inspector_private_pem" -outform DER | tail -c 32 | base64 -w0)"
inspector_verify_key="$(openssl pkey -in "$inspector_private_pem" -pubout -outform DER | tail -c 32 | base64 -w0)"
[[ "$(printf '%s' "$inspector_signing_key" | base64 -d | wc -c)" -eq 32 ]] || fail_stage 3
[[ "$(printf '%s' "$inspector_verify_key" | base64 -d | wc -c)" -eq 32 ]] || fail_stage 3
sed -i \
  -e '/^MEDIA_INSPECTOR_SIGNING_KEY=/d' \
  -e '/^MEDIA_INSPECTOR_VERIFY_KEY=/d' \
  -e '/^MEDIA_INSPECTOR_BUILD_IDENTITY=/d' \
  "$env_file"
{
  printf 'MEDIA_INSPECTOR_SIGNING_KEY=%s\n' "$inspector_signing_key"
  printf 'MEDIA_INSPECTOR_VERIFY_KEY=%s\n' "$inspector_verify_key"
  # The final value is replaced with the content-addressed image ID after build.
  printf 'MEDIA_INSPECTOR_BUILD_IDENTITY=base2-media-inspector:%064d\n' 0
} >>"$env_file"
unset inspector_signing_key inspector_verify_key
rm -f -- "$inspector_private_pem"

stage="acme-bootstrap"; printf 'full-preview-stage:%s\n' "$stage" >&2
"$repo_root/scripts/bash/bootstrap-acme.sh" --directory "$repo_root/letsencrypt" --uid 1000 --gid 1000
compose=(docker compose --profile celery --profile media-scan --project-name "$project" --env-file "$env_file" -f "$compose_file")
if [[ "$preview_mode" == restricted ]]; then
  compose=(docker compose --profile celery --project-name "$project" --env-file "$env_file" -f "$compose_file")
fi
export COMPOSE_ENV_FILE="$env_file" COMPOSE_PARALLEL_LIMIT=2
stage="compose-build"; printf 'full-preview-stage:%s\n' "$stage" >&2
"${compose[@]}" build
if [[ "$preview_mode" == full ]]; then
inspector_image_ref="${project}-media-inspector"
inspector_image_id="$(docker image inspect --format '{{.Id}}' "$inspector_image_ref")"
[[ "$inspector_image_id" =~ ^sha256:[a-f0-9]{64}$ ]] || fail_stage 3
inspector_build_identity="base2-media-inspector:${inspector_image_id#sha256:}"
env_replacement="$(mktemp /run/base2-preview-env.XXXXXX)"
chmod 600 "$env_replacement"
awk -v identity="$inspector_build_identity" \
  'BEGIN { replaced=0 }
   /^MEDIA_INSPECTOR_BUILD_IDENTITY=/ { print "MEDIA_INSPECTOR_BUILD_IDENTITY=" identity; replaced=1; next }
   { print }
   END { if (!replaced) exit 3 }' "$env_file" >"$env_replacement" || fail_stage 3
mv -f -- "$env_replacement" "$env_file"
stage="clamav-warmup"; printf 'full-preview-stage:%s\n' "$stage" >&2
"${compose[@]}" up -d --no-build clamav
for attempt in $(seq 1 180); do
  clamav_id="$("${compose[@]}" ps -q clamav)"
  if [[ -n "$clamav_id" ]]; then
    clamav_state="$(docker inspect --format '{{.State.Status}}' "$clamav_id")"
    clamav_health="$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{end}}' "$clamav_id")"
    clamav_oom="$(docker inspect --format '{{.State.OOMKilled}}' "$clamav_id")"
    if [[ "$clamav_state" == "running" && "$clamav_health" == "healthy" && "$clamav_oom" == "false" ]]; then
      break
    fi
    if [[ "$clamav_oom" == "true" || "$clamav_state" == "exited" || "$clamav_health" == "unhealthy" ]]; then
      if [[ "$clamav_oom" == "true" ]]; then
        printf 'full-preview-warmup-cause:oom\n' >&2
      elif [[ "$clamav_state" == "exited" ]]; then
        printf 'full-preview-warmup-cause:exited\n' >&2
      else
        printf 'full-preview-warmup-cause:unhealthy\n' >&2
      fi
      fail_stage 4
    fi
  fi
  if [[ "$attempt" -eq 180 ]]; then
    printf 'full-preview-warmup-cause:deadline\n' >&2
    fail_stage 4
  fi
  sleep 2
done
unset clamav_id clamav_state clamav_health clamav_oom
fi
stage="migration-dependencies"; printf 'full-preview-stage:%s\n' "$stage" >&2
"${compose[@]}" up -d --no-build postgres redis
stage="database-role-bootstrap"; printf 'full-preview-stage:%s\n' "$stage" >&2
"${compose[@]}" run --rm workspace-db-role >/dev/null
stage="api-migrations"; printf 'full-preview-stage:%s\n' "$stage" >&2
"${compose[@]}" run --rm --no-deps --entrypoint python api-migrate -m api.scripts.migrate >/dev/null
stage="django-migrations"; printf 'full-preview-stage:%s\n' "$stage" >&2
# Bypass the serving entrypoint: it performs its own long-running gunicorn
# startup after migrations, which can make this bounded one-shot gate hang.
"${compose[@]}" run --rm --no-deps --entrypoint python django manage.py migrate --noinput >/dev/null
stage="preview-lifecycle-bootstrap"; printf 'full-preview-stage:%s\n' "$stage" >&2
"${compose[@]}" run --rm --no-deps -e BASE2_PREVIEW_APPROVED_PROFILE="$site_profile" -e BASE2_PREVIEW_LIFECYCLE_ENABLED=true --entrypoint python api -m api.scripts.ensure_preview_lifecycle
stage="compose-up"; printf 'full-preview-stage:%s\n' "$stage" >&2
"${compose[@]}" up -d --no-build
stage="media-inspector-identity"; printf 'full-preview-stage:%s\n' "$stage" >&2
if [[ "$preview_mode" == full ]]; then
inspector_container_id="$("${compose[@]}" ps -q media-inspector)"
[[ -n "$inspector_container_id" ]] || fail_stage 3
running_inspector_image="$(docker inspect --format '{{.Image}}' "$inspector_container_id")"
[[ "$running_inspector_image" == "$inspector_image_id" ]] || fail_stage 3
unset inspector_image_ref inspector_image_id inspector_build_identity inspector_container_id running_inspector_image
fi
stage="service-inventory"; printf 'full-preview-stage:%s\n' "$stage" >&2
inventory="$("${compose[@]}" config --services 2>/dev/null)" || fail_stage 3
[[ -n "$inventory" ]] || fail_stage 3
mapfile -t services <<<"$inventory"
declare -A listed=()
for service in "${services[@]}"; do
  [[ "$service" =~ ^[a-zA-Z0-9][a-zA-Z0-9_.-]*$ ]] || fail_stage 3
  [[ -z "${listed[$service]+present}" ]] || fail_stage 3
  listed[$service]=1
done
for service in react-app api postgres redis traefik; do
  [[ -n "${listed[$service]+present}" ]] || fail_stage 3
done
one_shot_services=(workspace-db-role media-inspector-spool-init)

stage="service-health"; printf 'full-preview-stage:%s\n' "$stage" >&2
for attempt in $(seq 1 180); do
  ready=0
  pending=()
  for service in "${services[@]}"; do
    container_id="$("${compose[@]}" ps -a -q "$service")"
    if [[ -z "$container_id" ]]; then pending+=("$service:absent"); continue; fi
    state="$(docker inspect --format '{{.State.Status}}' "$container_id")"
    health="$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{end}}' "$container_id")"
    exit_code="$(docker inspect --format '{{.State.ExitCode}}' "$container_id")"
    if [[ " ${one_shot_services[*]} " == *" $service "* ]]; then
      if [[ "$state" == "exited" && "$exit_code" == "0" ]]; then
        ready=$((ready + 1))
      else
        pending+=("$service:$state:exit-$exit_code")
      fi
      continue
    fi
    if [[ "$state" == "running" && "$health" == "healthy" ]]; then
      ready=$((ready + 1))
    else
      pending+=("$service:$state:${health:-none}")
    fi
  done
  [[ "$ready" -eq "${#services[@]}" ]] && break
  if [[ "$attempt" -eq 180 ]]; then
    printf 'full preview services did not become healthy: %s\n' "${pending[*]}" >&2
    fail_stage 4
  fi
  sleep 2
done

stage="application-owner"; printf 'full-preview-stage:%s\n' "$stage" >&2
if [[ -e /run/base2-owner.json ]]; then
  [[ "$site_profile" == base2-obsidian ]] || fail_stage 2
  [[ -f /run/base2-owner.json && ! -L /run/base2-owner.json ]] || fail_stage 2
  [[ "$(stat -c %a /run/base2-owner.json)" == "600" ]] || fail_stage 2
  "${compose[@]}" exec -T -e BASE2_OWNER_ENABLED=true api python -m api.scripts.ensure_owner --stdin < /run/base2-owner.json
  rm -f -- /run/base2-owner.json
fi

stage="traefik-policy"; printf 'full-preview-stage:%s\n' "$stage" >&2
traefik_id="$("${compose[@]}" ps -q traefik)"
docker exec "$traefik_id" sh -ec '
  grep -F "https://acme-staging-v02.api.letsencrypt.org/directory" /tmp/traefik.yml >/dev/null
  grep -F "acme-staging.json" /tmp/traefik.yml >/dev/null
  ! grep -F "acme-v02.api.letsencrypt.org/directory" /tmp/traefik.yml >/dev/null
  grep -F "operator-basic-auth" /tmp/dynamic.yml >/dev/null
  grep -F "owner-allow-ip" /tmp/dynamic.yml >/dev/null
'

stage="receipt"; printf 'full-preview-stage:%s\n' "$stage" >&2
python3 - "$source_commit" "$archive_sha256" "${#services[@]}" "$preview_mode" "$site_profile" "$profile_digest" <<'PY'
import json, sys
print(json.dumps({
    "ok": True, "sourceCommit": sys.argv[1], "sourceArchiveSha256": sys.argv[2],
    "servicesHealthy": int(sys.argv[3]), "certificateMode": "letsencrypt-staging-only",
    "mode": "full-preview", "secretValuesEmitted": 0,
    "previewMode": sys.argv[4], "profileId": sys.argv[5], "profileDigest": sys.argv[6],
}, sort_keys=True))
PY
