#!/usr/bin/env bash
# Bounded staging only. Never upload the local raw logs.
set -u
name=${1:-}
report() {
  printf 'base2-stage {"stage":"%s","reason":"%s","exit":%d}\n' "$name" "$1" "$2"
}
[[ "$name" =~ ^[a-z][a-z0-9_-]{0,31}$ ]] || { name=unknown; report invalid-input 125; exit 125; }
(( $# >= 6 )) && [[ "$5" == -- ]] || { report invalid-input 125; exit 125; }
cap=$2 reserve=$3 deadline=$4
shift 5
for value in "$cap" "$reserve" "$deadline"; do
  [[ "$value" =~ ^(0|[1-9][0-9]{0,9})$ ]] || { report invalid-input 125; exit 125; }
done
(( cap > 0 && reserve > 0 )) || { report invalid-input 125; exit 125; }
IFS=' .' read -r boot_seconds _ < /proc/uptime || { report clock-unavailable 125; exit 125; }
[[ "$boot_seconds" =~ ^[0-9]{1,10}$ ]] || { report clock-unavailable 125; exit 125; }
# One extra second for flooring and two for timeout's TERM-to-KILL grace.
(( boot_seconds + cap + reserve + 3 <= deadline )) || { report incomplete-budget 125; exit 125; }
timeout_bin=$(command -v timeout) || { report watchdog-unavailable 125; exit 125; }
umask 077
[[ ${RUNNER_TEMP:-} == /* && -d "$RUNNER_TEMP" ]] || { report private-log-unavailable 125; exit 125; }
dir=$(mktemp -d "$RUNNER_TEMP/base2-stage.XXXXXXXX" 2>/dev/null) || { report private-log-unavailable 125; exit 125; }
# Open logs before launching; only timeout owns its separate diagnostic stream.
{ : > "$dir/native.log" && : > "$dir/watchdog.log"; } 2>/dev/null || {
  report private-log-unavailable 125; exit 125;
}
LC_ALL=C "$timeout_bin" --verbose --kill-after=2s "${cap}s" bash -c 'exec >&3 2>&3; exec 3>&-; ulimit -f 8192 || exit 125; exec "$@"' stage "$@" \
  3>"$dir/native.log" >/dev/null 2>"$dir/watchdog.log"
code=$?
if (( code != 0 )); then
  LC_ALL=C grep -m 1 -E '^::error::Protected staging refused: stage=(entry|exact-source|eligible-host|protected-package-check|extract-sealed-bundle|pinned-playwright-archive|install-sealed-protected-files|atomic-publish-protected-path) exit=[0-9]{1,3} cleanup=[01]; no browser began[.]$' "$dir/native.log" || :
fi
if grep -q '^timeout: sending signal ' "$dir/watchdog.log"; then
  report incomplete-timeout "$code"
elif (( code == 0 )); then
  report success 0
else
  report native-nonzero "$code"
fi
exit "$code"
