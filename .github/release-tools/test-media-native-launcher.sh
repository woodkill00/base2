#!/bin/bash
# Offline only: no accepted launcher command, privilege transition, or browser.
set -euo pipefail
here="$(cd -- "$(dirname -- "$0")" && pwd)"
bash -n "$here/media-native-launcher"
"${NODE:-node}" --check "$here/media-native-guard.cjs"
"${NODE:-node}" - "$here/media-native-guard.cjs" <<'JS'
const assert=require('node:assert/strict');
const { resultCode }=require(process.argv[2]);
assert.equal(resultCode({exit:0},true,124),124);
assert.equal(resultCode({exit:0},true,143),143);
assert.equal(resultCode({exit:0},false,null),2);
assert.equal(resultCode({exit:0},true,null),0);
assert.equal(resultCode({exit:7},false,null),7);
JS
reject() {
  local expected=$1 log code=0; shift
  log=$(bash "$here/media-native-launcher" "$@" 2>&1) || code=$?
  [[ $code == 2 && $log == *"$expected"* ]]
}
reject unexpected-command-or-user -- npm --prefix react-app run forbidden
reject unexpected-command-or-user -- npm --prefix react-app run test:media-release --skip
reject invalid-namespace-account --internal /fixture 0 0 ubuntu24 example
printf 'Offline Media launcher checks passed.
'
