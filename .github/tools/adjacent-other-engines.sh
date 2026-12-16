#!/usr/bin/bash
set -euo pipefail
[[ $(id -u) != 0 && $# == 2 ]] || { echo 'invalid adjacent non-Chromium invocation'; exit 2; }
case "$1" in
  journeys)
    config=playwright.journeys.config.mjs
    spec=e2e/journeys/public-journeys.spec.ts
    pattern='light preference, enlarged text and keyboard contact submission'
    expected=2
    projects=(--project=firefox --project=webkit)
    ;;
  workspace)
    config=playwright.workspace-release.config.mjs
    spec=e2e/workspace/workspace-release.spec.ts
    pattern='workspace (records and schema|imports and exports) are accessible, responsive, and visually stable'
    expected=4
    projects=(--project=firefox-desktop --project=webkit-mobile)
    ;;
  *) echo 'unsupported non-Chromium suite'; exit 2 ;;
esac
[[ $2 == /* && ${PLAYWRIGHT_BROWSERS_PATH:-} == /* && ${GITHUB_RUN_ID:-} =~ ^[0-9]+$ && ${GITHUB_RUN_ATTEMPT:-} =~ ^[1-9][0-9]*$ ]] || exit 2
[[ "$(awk -F: 'NR>2 {gsub(/ /,"",$1); print $1}' /proc/net/dev)" == lo ]] || { echo 'non-Chromium namespace was not isolated'; exit 2; }
[[ -z "$(awk 'NR>1 {print}' /proc/net/route)" ]] || exit 2
unset PW_TEST_CONNECT_WS_ENDPOINT PW_TEST_CONNECT_WS_HEADERS
export npm_config_offline=true
set +e
list=$(node node_modules/@playwright/test/cli.js test --list --reporter=list --config "$config" "$spec" --grep "$pattern" "${projects[@]}" 2>&1)
listed=$?
set -e
if [[ $listed != 0 ]] || ! grep -qx "Total: $expected tests in 1 file" <<< "$list"; then
  printf 'non-Chromium inventory mismatch: %s expected=%s list-exit=%s\n' "$1" "$expected" "$listed"
  exit 2
fi
printf 'non-Chromium exact inventory: %s count=%s\n' "$1" "$expected"
exec node node_modules/@playwright/test/cli.js test --config "$config" "$spec" --grep "$pattern" "${projects[@]}"   --reporter=line --update-snapshots=none --output "$2"
