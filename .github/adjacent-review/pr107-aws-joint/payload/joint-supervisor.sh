#!/usr/bin/bash
set -Eeuo pipefail
umask 077
guard_failed() { trap - ERR; printf '%s\n' '{"stage":"joint-integrity-preflight","status":"not-run","nativeVerdict":"not-run"}'; exit 2; }
trap guard_failed ERR
# Offline-verifiable supervisor; intentionally not wired to a workflow.
[[ $# == 5 ]] || exit 2
profile=$1 tool=$2 out=$3 deadline=$4 manifest_sha=$5
[[ $profile == ubuntu24/20261129.29.1/7.0.0-1018-aws ]] || { printf '%s\n' '{"stage":"admission","status":"wrong-worker-no-work"}'; exit 2; }
[[ $deadline =~ ^[0-9]{1,10}$ && $manifest_sha =~ ^[a-f0-9]{64}$ ]] || exit 2
[[ $tool == /* && $out == /* && ! -L $tool && ! -L $out && -d $tool && -d $out ]]
[[ $(realpath -e -- "$tool") == "$tool" && $(realpath -e -- "$out") == "$out" && $tool != "$out" ]]
[[ ! -L $tool/pins.sha256 && -f $tool/pins.sha256 ]]
printf '%s  %s\n' "$manifest_sha" "$tool/pins.sha256" | sha256sum -c --status -
declare -A caps=( [operations]=300 [contact]=300 [workspace]=420 )
declare -A slots=()
for stage in operations contact workspace; do
  slots[$stage]="$out/$stage"
  [[ ! -e ${slots[$stage]} && ! -L ${slots[$stage]} ]]
  [[ ! -L $tool/$stage.sh && -f $tool/$stage.sh ]]
  expected=$(awk -v n="$stage.sh" '$2==n && NF==2{print $1; c++}END{if(c!=1)exit 2}' "$tool/pins.sha256")
  [[ $expected =~ ^[a-f0-9]{64}$ ]]
  printf '%s  %s\n' "$expected" "$tool/$stage.sh" | sha256sum -c --status -
done
report="$out/supervisor.jsonl"
[[ ! -e $report && ! -L $report ]]
( set -o noclobber; : > "$report" )
trap - ERR
mark() { printf '{"stage":"%s","status":"%s","nativeExit":%d}\n' "$1" "$2" "$3" | tee -a "$report"; }
time_now() { local a; IFS=' .' read -r a _ < /proc/uptime; [[ $a =~ ^[0-9]+$ ]]; printf %s "$a"; }
bad=0
for stage in operations contact workspace; do
  start=$(time_now); left=$((deadline-start-5))
  if (( left < 1 )); then mark "$stage" time-budget-exhausted 124; exit 124; fi
  limit=${caps[$stage]}; (( limit <= left )) || limit=$left
  lane=${slots[$stage]}; mkdir -m 700 -- "$lane"
  child=0
  /usr/bin/timeout --signal=TERM --kill-after=2 "$limit" /usr/bin/bash "$tool/$stage.sh" "$lane" "$((start+limit))" > "$lane/child.private.log" 2>&1 || child=$?
  if (( child==124 || child==137 || $(time_now)>=deadline )); then mark "$stage" time-budget-exhausted "$child"; exit 124; fi
  [[ -f $lane/verdict && ! -L $lane/verdict && -f $lane/cleanup && ! -L $lane/cleanup && -f $lane/safe.json && ! -L $lane/safe.json ]] || { mark "$stage" evidence-incomplete "$child"; exit 2; }
  [[ $(stat -c %s -- "$lane/verdict") -le 64 && $(stat -c %s -- "$lane/cleanup") -le 16 ]]
  [[ $(<"$lane/cleanup") == verified && ! -e $lane/private && ! -L $lane/private ]] || { mark "$stage" cleanup-incomplete "$child"; exit 2; }
  python3 -c 'import json,os,sys
p,stage=sys.argv[1:]; assert 0<os.stat(p).st_size<65536
d=json.load(open(p)); assert isinstance(d,dict) and d.get("stage")==stage and d.get("provider")=="aws"' "$lane/safe.json" "$stage" || { mark "$stage" evidence-incomplete "$child"; exit 2; }
  verdict=$(<"$lane/verdict")
  case "$child/$verdict" in
    0/native-pass) mark "$stage" native-pass "$child" ;;
    1/native-reference-refused|1/native-case-failure) mark "$stage" "$verdict" "$child"; (( bad >= 1 )) || bad=1 ;;
    2/scoped-not-run)
      [[ "$stage" == contact || "$stage" == workspace ]] || exit 2
      python3 - "$lane/safe.json" <<'SCOPED'
import json,sys
e=json.load(open(sys.argv[1]))
assert e.get("status")=="not-run" and e.get("nativeVerdict")=="not-run"
cache=e.get("cachePreflight",{}); linkage=e.get("dependencyPreflight",{})
assert (cache.get("scoped") is True and cache.get("cause")=="cache-download-failed") or linkage.get("cause") in ("browser-shared-library-missing","browser-dlopen-library-missing")
SCOPED
      mark "$stage" scoped-not-run "$child"; bad=2 ;;

    *) mark "$stage" evidence-incomplete "$child"; exit 2 ;;
  esac
done
exit "$bad"
