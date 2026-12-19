#!/usr/bin/bash
set -Eeuo pipefail
umask 077
[[ $# == 2 && $1 == /* && $2 =~ ^[0-9]{1,12}$ ]] || exit 2
lane=$1; deadline=$2; bundle=$(dirname -- "$(realpath -e -- "$0")")
printf '%s  %s\n' 9ac79898475596c8b21526920dcc7cea735fbb42b2e5702258735fcec18afc2f "$bundle/payload.sha256" | sha256sum -c --status -
(cd "$bundle"; sha256sum -c --status payload.sha256)
case "${0##*/}" in contact.sh) stage=contact; suite=journeys; engine=other; launch=adjacent-other-engines.sh; cmp=adjacent-sequence-evidence.cjs ;; workspace.sh) stage=workspace; suite=workspace; engine=webkit; launch=pr107-workspace-webkit-only.sh; cmp=volcano-two-exact-evidence.cjs ;; *) exit 2 ;; esac
[[ -d "$lane" && ! -L "$lane" && $(realpath -e -- "$lane") == "$lane" && $(stat -c %u:%a "$lane") == "$(id -u):700" ]]
checkout=$PWD; uid=$(id -u); gid=$(id -g)
[[ $uid != 0 && $(uname -r) == 7.0.0-1018-aws && "${ImageOS:-}/${ImageVersion:-}" == ubuntu24/20261129.29.1 ]]
[[ "${GITHUB_RUN_ID:-}" =~ ^[1-9][0-9]{0,18}$ && "${GITHUB_RUN_ATTEMPT:-}" == 1 ]]
[[ "$(git rev-parse HEAD)" == 7029f5b8ea823f53f56b48bdc2985401a4ea6f54 && "$(git rev-parse HEAD^{tree})" == 7e722d12e51be117bae501cdfce420f2b3b82945 ]]
node=/var/lib/base2-release-tools/node/bin/node
[[ $("$node" --version) == v24.20.0 ]]
"$node" -e 'if(require("/var/lib/base2-adjacent-tools/playwright-core/package.json").version!=="1.58.2")process.exit(2)'
# Read-only shared, sibling-independent cache roots staged by approved outer workflow.
cache=${BASE2_NONCHROM_CACHE_ROOT:?}/$stage
[[ -d $cache && ! -L $cache && $(realpath -e -- "$cache") == "$cache" ]]
for path in "$bundle/$stage/tools/$launch" "$bundle/$stage/tools/$cmp" "$bundle/$stage/tools/adjacent-host-proof.py" "$bundle/aws_other_adapter.py"; do [[ -f $path && ! -L $path && $(realpath -e -- "$path") == "$path" ]]; done
p="$lane/private"; mkdir -m 0700 -- "$p"; mkdir -m 0700 -- "$p/home"
dst="$checkout/.artifacts/adjacent-native-other/$GITHUB_RUN_ID-1/$suite/case-files"
[[ ! -e ${dst%/*} && ! -L ${dst%/*} ]]
export BASE2_APPROVED_REFERENCE_BASE=79dfe99248697c00bb0bb63db31102e12768a2c6
export BASE2_EVIDENCE_SOURCE=7029f5b8ea823f53f56b48bdc2985401a4ea6f54
export BASE2_EVIDENCE_TREE=7e722d12e51be117bae501cdfce420f2b3b82945
code=2; compare=2; result=2; cleaned=incomplete
clean_owned() {
  if [[ -e ${dst%/*} || -L ${dst%/*} ]]; then
    /usr/bin/python3 "$bundle/aws_other_adapter.py" cleanup "$checkout" "$GITHUB_RUN_ID" "$suite" >/dev/null || return 1
  fi
  [[ ! -e ${dst%/*} && ! -L ${dst%/*} && "$p" == "$lane/private" && ! -L "$p" ]] || return 1
  if [[ -e $p ]]; then
    [[ $(realpath -e -- "$p") == "$p" && $(stat -c %u -- "$p") == "$uid" ]] || return 1
    find -P "$p" -xdev -depth -delete || return 1
  fi
  [[ ! -e $p && ! -L $p ]] || return 1
  [[ "$cache" == "${BASE2_NONCHROM_CACHE_ROOT:?}/$stage" && ! -L "$cache" ]] || return 1
  if [[ -e $cache ]]; then
    [[ $(realpath -e -- "$cache") == "$cache" && $(stat -c %u -- "$cache") == "$uid" ]] || return 1
    find -P "$cache" -xdev -depth -delete || return 1
  fi
  [[ ! -e $cache && ! -L $cache ]] || return 1
  cleaned=verified
}
finish() {
  local rc=$?
  trap - EXIT
  if [[ $cleaned != verified ]]; then clean_owned || cleaned=incomplete; fi
  [[ -s "$lane/safe.json" ]] || printf '{"stage":"%s","provider":"aws","status":"evidence-incomplete","nativeExit":%d}\n' "$stage" "$code" > "$lane/safe.json"
  printf '%s\n' "$cleaned" > "$lane/cleanup"
  (( code == 124 || code == 137 || rc == 124 )) && exit 124
  if (( rc == 2 && code == 2 )) && [[ $cleaned == verified && -f "$lane/scoped-not-run" && ! -L "$lane/scoped-not-run" ]]; then
    printf 'scoped-not-run\n' > "$lane/verdict"; exit 2
  fi
  (( rc == 0 )) || { printf "not-run\n" > "$lane/verdict"; exit 2; }
  case "$result,$cleaned" in 0,verified) printf 'native-pass\n' > "$lane/verdict"; exit 0 ;; 3,verified) printf 'native-reference-refused\n' > "$lane/verdict"; exit 1 ;; 4,verified) printf 'native-case-failure\n' > "$lane/verdict"; exit 1 ;; esac
  printf 'not-run\n' > "$lane/verdict"
  (( code == 124 || code == 137 || rc == 124 )) && exit 124
  exit 2
}
trap finish EXIT
# Stage-owned binary cache only. No apt, no --with-deps, and no shared cache writes.
[[ "$(find -P "$cache" -mindepth 1 -maxdepth 1 -print -quit)" == "" && $(stat -c %u:%a "$cache") == "$(id -u):700" ]]
emit_cache_not_run() {
  [[ $1 == cache-download-failed || $1 == cache-download-timeout || $1 == cache-budget-exhausted ]]
  printf '{"stage":"%s","provider":"aws","status":"not-run","nativeVerdict":"not-run","cachePreflight":{"cause":"%s","scoped":true}}\n' "$stage" "$1" > "$lane/safe.json"
}
IFS=' .' read -r clock _ < /proc/uptime
rem=$(( deadline-clock-20 ))
if (( rem < 1 )); then code=124; emit_cache_not_run cache-budget-exhausted; exit 124; fi
(( rem <= 100 )) || rem=100
engines=(webkit); [[ $stage != contact ]] || engines=(firefox webkit)
install_rc=0
/usr/bin/timeout --kill-after=2s "${rem}s" /usr/bin/env -i PATH=/var/lib/base2-release-tools/node/bin:/usr/bin:/bin HOME="$p/home" TMPDIR="$p/home" CI=1 PLAYWRIGHT_BROWSERS_PATH="$cache" "$node" react-app/node_modules/@playwright/test/cli.js install "${engines[@]}" > "$p/cache-install.private.log" 2>&1 || install_rc=$?
if (( install_rc == 124 || install_rc == 137 )); then code=124; emit_cache_not_run cache-download-timeout; exit 124; fi
if (( install_rc != 0 )); then
  emit_cache_not_run cache-download-failed
  printf '%s\n' 'cache-download-failed' > "$lane/scoped-not-run"
  exit 2
fi
# Linkage only: run after Operations under the supervisor's same monotonic deadline.
for browser in $([[ $stage == contact ]] && printf 'firefox webkit' || printf 'webkit'); do
  case "$browser" in firefox) rev=1509 ;; webkit) rev=2248 ;; *) exit 2 ;; esac
  pcode=0
  /usr/bin/python3 -B "$bundle/browser_linkage_probe.py" "$browser" "$cache/$browser-$rev" "$((deadline-15))" > "$p/$browser-linkage.json" || pcode=$?
  if (( pcode != 0 )); then
    /usr/bin/python3 - "$p/$browser-linkage.json" "$lane/safe.json" "$stage" <<'PREBROWSER'
import json,sys
source,dest,stage=sys.argv[1:]
e=json.load(open(source)); assert e.get('nativeVerdict')=='not-run' and e.get('status')=='not-run'
with open(dest,'x',encoding='utf8') as f:json.dump({'stage':stage,'provider':'aws','status':'not-run','nativeVerdict':'not-run','dependencyPreflight':e},f,sort_keys=True)
PREBROWSER
    if (( pcode == 124 )); then code=124; exit 124; fi
    if /usr/bin/python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); sys.exit(0 if d.get("cause") in ("browser-shared-library-missing","browser-dlopen-library-missing") else 2)' "$p/$browser-linkage.json"; then
      printf '%s\n' 'linkage-unavailable' > "$lane/scoped-not-run"
    fi
    exit 2
  fi
done
IFS=' .' read -r now _ < /proc/uptime; rem=$(( deadline-now-15 )); (( rem >= 1 )) || { code=124; exit 124; }
install -d -m 0700 -- "${dst%/*}"
code=0
sudo -n /usr/bin/timeout --kill-after=2s "${rem}s" /usr/bin/unshare --net -- /bin/bash -ec '
  /usr/sbin/ip link set lo up
  exec /usr/bin/setpriv --reuid "$1" --regid "$2" --clear-groups --no-new-privs /usr/bin/env -i PATH=/var/lib/base2-release-tools/node/bin:/usr/bin:/bin HOME="$3" TMPDIR="$3" CI=1 GITHUB_ACTIONS=true GITHUB_RUN_ID="$4" GITHUB_RUN_ATTEMPT=1 ImageOS=ubuntu24 ImageVersion=20261129.29.1 PLAYWRIGHT_BROWSERS_PATH="$5" /bin/bash -ec '"'"'cd -- "$1/react-app"; if [[ $4 == contact ]]; then exec /bin/bash "$2" journeys "$3"; else exec /bin/bash "$2" "$3"; fi'"'"' bash "$6" "$7" "$8" "$9"
' bash "$uid" "$gid" "$p/home" "$GITHUB_RUN_ID" "$cache" "$checkout" "$bundle/$stage/tools/$launch" "$dst" "$stage" > "$p/native.log" 2>&1 || code=$?
host=0
extra=()
[[ $stage != workspace ]] || extra+=(7.0.0-1018-aws)
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$bundle/$stage/tools" /usr/bin/python3 "$bundle/$stage/tools/adjacent-host-proof.py" "$suite" "$engine" "$p/native.log" "$code" "${extra[@]}" > "$p/host.json" || host=$?
if [[ -d $dst && ! -L $dst ]]; then compare=0; "$node" "$bundle/$stage/tools/$cmp" "$suite" "$checkout" "$dst" "[$code]" "$engine" > "$p/compare.json" || compare=$?; fi
if (( host == 0 )) && [[ -s $p/compare.json ]]; then
  result=0
  /usr/bin/python3 "$bundle/aws_other_adapter.py" join "$suite" "$GITHUB_RUN_ID" "$p/compare.json" "$p/host.json" "$code" "$compare" > "$p/join.json" || result=$?
  /usr/bin/python3 - "$p/join.json" "$stage" "$lane/safe.json" <<'JOIN'
import json,sys,pathlib
src,stage,out=sys.argv[1:]
p=pathlib.Path(src)
assert 0<p.stat().st_size<60_000
e=json.loads(p.read_text()); assert isinstance(e,dict)
e['stage']=stage;e['provider']='aws'
with open(out,'x',encoding='utf8') as f: json.dump(e,f,sort_keys=True)
JOIN
fi
clean_owned
[[ $code != 124 && $code != 137 ]] || exit 124
git diff --quiet HEAD -- react-app/e2e
exit 0
