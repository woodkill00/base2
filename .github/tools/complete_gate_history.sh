#!/usr/bin/env bash
# Keep the release checkout read-consistent across the pinned Playwright suites.
set -euo pipefail

[[ "$#" == 1 && -f "$1" ]] || { echo "::error::Missing complete gate step script."; exit 1; }
head="$(git rev-parse HEAD)"
tree="$(git rev-parse HEAD^{tree})"
base="${BASE2_COVERAGE_BASE_SHA:?exact release base required}"
verify_history() {
  [[ "$base" =~ ^[0-9a-f]{40}$ &&
     "$(git rev-parse HEAD)" == "$head" &&
     "$(git rev-parse HEAD^{tree})" == "$tree" &&
     "$(git rev-parse --is-shallow-repository)" == false ]] &&
    git merge-base --is-ancestor "$base" "$head"
}
if ! verify_history; then
  echo "::error::Complete gate requires the full exact checkout and release-base ancestry."
  exit 1
fi

report_event="$(mktemp "${RUNNER_TEMP:?runner temporary directory required}/base2-playwright-event.XXXXXX")"
trap 'rm -f -- "$report_event"' EXIT
# Playwright 1.58.2 automatically depth-fetches this optional report-only base
# when provided, truncating the history used by later release checks. Preserve
# the PR title and number for report links; the real base remains available to
# release checks via BASE2_COVERAGE_BASE_SHA. Never change the provider payload.
python3 - "$GITHUB_EVENT_PATH" "$report_event" "$base" "$head" <<'PY'
import json
import sys
from pathlib import Path

source, target, base, head = sys.argv[1:]
pr = json.loads(Path(source).read_text(encoding="utf-8"))["pull_request"]
if pr["base"]["sha"] != base or pr["head"]["sha"] != head:
    raise SystemExit("Complete gate event identity does not match the exact checkout.")
Path(target).write_text(json.dumps({
    "pull_request": {"title": pr["title"], "number": pr["number"], "base": {}},
}), encoding="utf-8")
PY

gate_status=0
GITHUB_EVENT_PATH="$report_event" bash --noprofile --norc -e -o pipefail "$1" || gate_status=$?
if ! verify_history; then
  echo "::error::Complete gate checkout identity or full history changed during execution."
  exit 1
fi
echo "Complete gate verified exact HEAD, tree and full release-base ancestry after execution."
exit "$gate_status"
