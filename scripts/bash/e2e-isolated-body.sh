#!/usr/bin/env bash
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
compose_file="$repo_root/e2e/docker-compose.e2e.yml"
project="base2-e2e-isolated"
lock_file="$repo_root/.artifacts/e2e-isolated.lock"
lock_fd="${BASE2_SECURE_LOCK_FD:-}"
[[ "$lock_fd" =~ ^[0-9]+$ ]] || { printf 'ERROR: secure E2E lock capability is missing\n' >&2; exit 2; }
python3 "$repo_root/scripts/python/secure_file_lock.py" \
  --lock "$lock_file" --root "$repo_root" --verify-fd "$lock_fd"
unset BASE2_SECURE_LOCK_FD

E2E_SITE_PROFILE="${E2E_SITE_PROFILE-base2-obsidian}"
case "$E2E_SITE_PROFILE" in
  base2-obsidian|journey-reference) ;;
  *) printf 'ERROR: invalid E2E_SITE_PROFILE\n' >&2; exit 2 ;;
esac
export E2E_SITE_PROFILE

E2E_API_PORT="${E2E_API_PORT:-15001}"
E2E_TEST_SUPPORT_PORT="${E2E_TEST_SUPPORT_PORT:-15002}"
E2E_WEB_PORT="${E2E_WEB_PORT:-18080}"

validate_port() {
  local name="$1" value="$2"
  if [[ ! "$value" =~ ^[0-9]{4,5}$ ]] || ((value < 1024 || value > 65535)); then
    printf 'ERROR: %s must be a numeric unprivileged TCP port\n' "$name" >&2
    exit 2
  fi
}

validate_port E2E_API_PORT "$E2E_API_PORT"
validate_port E2E_TEST_SUPPORT_PORT "$E2E_TEST_SUPPORT_PORT"
validate_port E2E_WEB_PORT "$E2E_WEB_PORT"
if [[ "$E2E_API_PORT" == "$E2E_TEST_SUPPORT_PORT" || "$E2E_API_PORT" == "$E2E_WEB_PORT" || "$E2E_TEST_SUPPORT_PORT" == "$E2E_WEB_PORT" ]]; then
  printf 'ERROR: isolated E2E ports must be distinct\n' >&2
  exit 2
fi

export E2E_API_PORT E2E_TEST_SUPPORT_PORT E2E_WEB_PORT
export E2E_WEB_ORIGIN="http://127.0.0.1:$E2E_WEB_PORT"

# The exact MediaInfo test workflow reuses this lock, profile and port contract.
# No other CI call may select the specialized private loopback services.
if [[ -n "${BASE2_E2E_MEDIA_IMAGE_ID:-}" ]]; then
  bash "$repo_root/scripts/bash/e2e-mediainfo-http-body.sh" "$repo_root"
  exit
fi

# Local service proof only: loopback HTTP/non-Secure cookies, not edge TLS acceptance.
# A ready asset fixture is not scanner acceptance; controlled-clock calls are not beat proof.
# Every profile owns separate JSON, traces, screenshots and reports. Check both
# parent and leaf before Playwright may clean its selected output directory.
for directory in artifacts test-results playwright-report; do
  parent="$repo_root/e2e/$directory"
  leaf="$parent/$E2E_SITE_PROFILE"
  for target in "$parent" "$leaf"; do
    [[ ! -L "$target" && ( ! -e "$target" || -d "$target" ) ]] || { printf 'ERROR: unsafe E2E artifact directory\n' >&2; exit 2; }
    mkdir -p "$target"
    chmod 700 "$target"
  done
done
artifacts="$repo_root/e2e/artifacts/$E2E_SITE_PROFILE"
export PLAYWRIGHT_HTML_OUTPUT_DIR="$repo_root/e2e/playwright-report/$E2E_SITE_PROFILE"
for name in profile.txt source-commit.txt playwright.json compose-ps.txt compose.log compose-startup.log cleanup.log exit-code.txt; do
  member="$artifacts/$name"
  [[ ! -L "$member" && ( ! -e "$member" || -f "$member" ) ]] || { printf 'ERROR: unsafe E2E artifact member\n' >&2; exit 2; }
  rm -f -- "$member"
done
git -C "$repo_root" rev-parse HEAD > "$artifacts/source-commit.txt"
printf '%s\n' "$E2E_SITE_PROFILE" > "$artifacts/profile.txt"
export PLAYWRIGHT_JSON_OUTPUT_NAME="$artifacts/playwright.json"

compose=(docker compose -p "$project" -f "$compose_file")
compose_observed() {
  local operation="$1"
  shift
  if [[ "${BASE2_ISOLATED_COMPOSE_EVIDENCE:-}" == 1 && "${GITHUB_ACTIONS:-}" == true ]]; then
    python3 "$repo_root/scripts/python/observe_isolated_compose.py" "$operation" -- "${compose[@]}" "$@"
  else
    "${compose[@]}" "$@"
  fi
}

cleanup() {
  local rc=$?
  trap - EXIT INT TERM
  "${compose[@]}" ps -a > "$artifacts/compose-ps.txt" 2>&1 || true
  "${compose[@]}" logs --no-color > "$artifacts/compose.log" 2>&1 || true
  if ((rc != 0)); then
    "${compose[@]}" logs --no-color --tail=200 workspace-db-role api-migrate django-migrate workspace-fixture api test-support react-app > "$artifacts/compose-startup.log" 2>&1 || true
  fi
  compose_observed final-cleanup down -v --remove-orphans > "$artifacts/cleanup.log" 2>&1 || { ((rc != 0)) || rc=1; }
  printf '%s\n' "$rc" > "$artifacts/exit-code.txt"
  exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

compose_observed initial-cleanup down -v --remove-orphans
compose_observed start up -d --build --wait --wait-timeout 240

ready=false
probe() {
  local status
  if status=$(curl --silent --output /dev/null --write-out '%{http_code}' --connect-timeout 1 --max-time 2 "$1"); then
    printf '%s' "$status"
  else
    printf '%s' '000'
  fi
}
for attempt in $(seq 1 90); do
  api=$(probe "http://127.0.0.1:$E2E_API_PORT/api/health")
  support=$(probe "http://127.0.0.1:$E2E_TEST_SUPPORT_PORT/synthetic-health")
  web=$(probe "http://127.0.0.1:$E2E_WEB_PORT/")
  if [[ "$api" == 2?? && "$support" == 2?? && "$web" == 2?? ]]; then
    ready=true
    break
  fi
  if ((attempt == 1 || attempt % 15 == 0)); then
    printf 'Health probe %s/90: API=%s test-support=%s frontend=%s\n' "$attempt" "$api" "$support" "$web"
  fi
  sleep 2
done
if [[ "$ready" != true ]]; then
  "${compose[@]}" ps >&2
  "${compose[@]}" logs --no-color >&2
  printf 'ERROR: isolated E2E stack did not become ready\n' >&2
  exit 1
fi

cd "$repo_root/e2e"
E2E_API_URL="http://127.0.0.1:$E2E_API_PORT" \
E2E_TEST_SUPPORT_URL="http://127.0.0.1:$E2E_TEST_SUPPORT_PORT" \
E2E_BASE_URL="$E2E_WEB_ORIGIN" \
E2E_TEST_KEY=local-e2e-key npm run test:ci -- --reporter=line,json --workers=1
