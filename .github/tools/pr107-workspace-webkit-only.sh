#!/usr/bin/bash
set -euo pipefail
[[ $(id -u) != 0 && $# == 1 && $1 == /* && ${PLAYWRIGHT_BROWSERS_PATH:-} == /* ]] || exit 2
[[ ${GITHUB_RUN_ID:-} =~ ^[0-9]+$ && ${GITHUB_RUN_ATTEMPT:-} == 1 ]] || exit 2
[[ "$(awk -F: 'NR>2 {gsub(/ /,"",$1); print $1}' /proc/net/dev)" == lo ]] || exit 2
[[ -z "$(awk 'NR>1 {print}' /proc/net/route)" ]] || exit 2
unset PW_TEST_CONNECT_WS_ENDPOINT PW_TEST_CONNECT_WS_HEADERS
unset PLAYWRIGHT_JSON_OUTPUT_FILE PLAYWRIGHT_JSON_OUTPUT_DIR PLAYWRIGHT_JSON_OUTPUT_NAME
export npm_config_offline=true
args=(test --config=playwright.workspace-release.config.mjs e2e/workspace/workspace-release.spec.ts
  --project=webkit-mobile --grep='^webkit-mobile workspace-release.spec.ts workspace (records and schema|imports and exports) are accessible, responsive, and visually stable$'
  --update-snapshots=none)
check_list() {
  node -e '
    const fs=require("node:fs");
    const assert=require("node:assert/strict");
    const raw=fs.readFileSync(0,"utf8");
    assert.ok(Buffer.byteLength(raw) <= 1024*1024);
    const j=JSON.parse(raw), rows=[];
    const expected=["workspace imports and exports are accessible, responsive, and visually stable",
      "workspace records and schema are accessible, responsive, and visually stable"];
    function walk(suites) {
      for(const s of suites) {
        for(const t of s.specs || []) {
          assert.equal(t.file,"workspace-release.spec.ts");
          assert.equal(t.tests.length,1);
          assert.equal(t.tests[0].projectName,"webkit-mobile");
          assert.equal(t.tests[0].expectedStatus,"passed");
          rows.push(t.title);
        }
        walk(s.suites || []);
      }
    }
    assert.deepEqual(j.errors,[]);
    walk(j.suites);
    assert.deepEqual(rows.sort(),expected);
  ' 2>/dev/null
}
if ! node node_modules/@playwright/test/cli.js "${args[@]}" --list --reporter=json | check_list; then
  echo '::error::Workspace WebKit test inventory invalid; no browser started.'
  exit 2
fi
echo 'Workspace WebKit inventory verified: 2 tests'
exec node node_modules/@playwright/test/cli.js "${args[@]}" --reporter=line --output "$1"
