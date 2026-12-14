#!/usr/bin/env bash
# Keep the raw trace private; retain closed progress and outcome independently.
set -euo pipefail
umask 077
[[ $# -ge 4 && ( "$1" == build || "$1" == runtime ) && "$3" == -- ]]
mode=$1
evidence=$2
shift 3
here=$(cd -- "$(dirname -- "$0")" && pwd -P)
[[ "$GITHUB_SHA" =~ ^[a-f0-9]{40}$ && "$GITHUB_RUN_ID" =~ ^[1-9][0-9]{0,18}$ &&
   "$GITHUB_RUN_ATTEMPT" =~ ^[1-9][0-9]{0,2}$ ]]
trace=$(mktemp "${RUNNER_TEMP:?}/base2-ffmpeg-console.XXXXXX")
trap 'rm -f -- "$trace"' EXIT
set +e
"$@" 2>&1 | tee "$trace" | python3 "$here/progress.py" "$mode" "$evidence/$mode-progress.json" \
  --head "$GITHUB_SHA" --run "$GITHUB_RUN_ID" --attempt "$GITHUB_RUN_ATTEMPT"
codes=("${PIPESTATUS[@]}")
set -e

code=${codes[0]}
state=passed
if (( codes[1] || codes[2] )); then
  state=diagnostics_failed
  code=2
elif (( code == 124 )); then
  state=timed_out
elif (( code == 137 )); then
  state=killed
elif (( code )); then
  state=failed
fi
# exitCode remains the wrapper result for existing consumers.
outcome="$evidence/$mode-outcome.json"
record() {
  printf '{"mode":"%s","status":"%s","exitCode":%d,"wrapperExitCode":%d,"childExitCode":%d,"traceExitCode":%d,"projectorExitCode":%d,"failureProjectorExitCode":%s}\n' \
    "$mode" "$state" "$code" "$code" "${codes[0]}" "${codes[1]}" "${codes[2]}" "$1"
}
record null > "$outcome"
if [[ "$mode" == build ]] && (( code != 0 )); then
  summary="$evidence/compile-failure.json"
  options=()
  if (( codes[1] == 0 )); then
    options+=(--recipe "$evidence/Dockerfile.candidate")
  fi
  if [[ "$state" == diagnostics_failed ]]; then
    options+=(--diagnostics-failed)
  fi
  projection=0
  python3 "$here/project_build_log.py" "$trace" "${options[@]}" \
    --head "$GITHUB_SHA" --run "$GITHUB_RUN_ID" --attempt "$GITHUB_RUN_ATTEMPT" \
    --exit-code "${codes[0]}" > "$summary" || projection=$?
  if (( projection )); then
    printf '%s\n' '{"status":"diagnostic_projection_failed"}' > "$summary"
  fi
  record "$projection" > "$outcome.tmp"
  mv -- "$outcome.tmp" "$outcome"
fi
tee -a "${GITHUB_STEP_SUMMARY:-/dev/null}" < "$outcome"
if [[ "$mode" == build ]] && (( code != 0 )); then
  tee -a "${GITHUB_STEP_SUMMARY:-/dev/null}" < "$summary"
fi
exit "$code"
