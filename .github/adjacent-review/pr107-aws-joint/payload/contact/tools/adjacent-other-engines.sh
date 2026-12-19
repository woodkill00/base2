#!/usr/bin/bash
set -euo pipefail
[[ $(id -u) != 0 && $# == 2 ]] || { echo 'invalid adjacent non-Chromium invocation'; exit 2; }
reporter=list
case "$1" in
  journeys)
    config=playwright.journeys.config.mjs
    spec=e2e/journeys/public-journeys.spec.ts
    protected_plan="$(dirname -- "$(realpath -- "$0")")/../release-tools/adjacent-native-plan.cjs"
    pattern=$(node -e 'process.stdout.write(require(process.argv[1]).planFor("journeys").filter)' "$protected_plan")
    reporter=json
    unset PLAYWRIGHT_JSON_OUTPUT_FILE PLAYWRIGHT_JSON_OUTPUT_DIR PLAYWRIGHT_JSON_OUTPUT_NAME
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
list=$(node node_modules/@playwright/test/cli.js test --list --reporter="$reporter" --update-snapshots=none --config "$config" "$spec" --grep "$pattern" "${projects[@]}" 2>&1)
listed=$?
set -e
inventory_ok=false
if [[ $listed == 0 && $1 == journeys ]]; then
  if printf '%s' "$list" | node -e '
    const fs=require("node:fs");
    try {
      const input=fs.readFileSync(0,"utf8");
      const verifier=require(process.argv[1]);
      if(Buffer.byteLength(input)>4*1024*1024 || !verifier.verifyJourneyListing(JSON.parse(input),"other"))
        process.exitCode=2;
    } catch {process.exitCode=2;}
  ' "$protected_plan"; then inventory_ok=true; fi
elif [[ $listed == 0 ]] && grep -qx "Total: $expected tests in 1 file" <<< "$list"; then
  inventory_ok=true
fi
if [[ $inventory_ok != true ]]; then
  printf 'non-Chromium inventory mismatch: %s expected=%s list-exit=%s\n' "$1" "$expected" "$listed"
  exit 2
fi
printf 'non-Chromium exact inventory: %s count=%s\n' "$1" "$expected"
exec node node_modules/@playwright/test/cli.js test --config "$config" "$spec" --grep "$pattern" "${projects[@]}"   --reporter=line --update-snapshots=none --output "$2"
