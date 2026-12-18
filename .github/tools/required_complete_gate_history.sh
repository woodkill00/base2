#!/usr/bin/env bash
# Run only the exact event candidate and preserve full history around Playwright.
set -euo pipefail
fail() { printf '::error::%s\n' "$1" >&2; exit 1; }
[[ "$#" == 1 ]] || fail 'Missing required release command.'
base="${BASE2_COVERAGE_BASE_SHA:?missing release base}"
head="${GITHUB_SHA:?missing event SHA}"
[[ "$base" =~ ^[0-9a-f]{40}$ && "$head" =~ ^[0-9a-f]{40}$ ]] || fail 'Invalid release source identifiers.'
[[ "$(git rev-parse HEAD)" == "$head" ]] || fail 'Release checkout does not match the event SHA.'
[[ "$(git rev-parse --is-shallow-repository)" == false ]] || fail 'Release checkout has incomplete Git history.'
git cat-file -e "$base^{commit}" || fail 'Release base Git object is unavailable.'
if git merge-base --is-ancestor "$base" "$head"; then
  :
else
  rc=$?
  [[ $rc == 1 ]] && fail 'Release base is not an ancestor of the exact candidate.'
  fail 'Git could not establish release ancestry.'
fi
report_event="$(mktemp "${RUNNER_TEMP:?}/base2-required-event.XXXXXX")"
trap 'rm -f -- "$report_event"' EXIT
if [[ "$GITHUB_EVENT_NAME" == pull_request ]]; then
  parents="$(git show -s --format=%P "$head")"
else
  parents=''
fi
python3 - "$GITHUB_EVENT_PATH" "$GITHUB_EVENT_NAME" "$report_event" "$base" "$head" "$parents" <<'PY'
import json
import sys
from pathlib import Path

source, event, target, base, head, parents = sys.argv[1:]
payload = json.loads(Path(source).read_bytes())
if event == "pull_request":
    pr = payload["pull_request"]
    if (pr["base"]["ref"] != "main" or pr["base"]["sha"] != base
            or parents.split() != [base, pr["head"]["sha"]]):
        raise SystemExit("PR candidate is not the exact expected integration commit.")
    sanitized = {"pull_request": {"title": pr["title"], "number": pr["number"], "base": {}}}
elif event == "merge_group":
    group = payload["merge_group"]
    if (group["base_ref"] != "refs/heads/main" or group["base_sha"] != base
            or group["head_sha"] != head):
        raise SystemExit("Merge group candidate does not match its provider event.")
    sanitized = {}
else:
    raise SystemExit("Unexpected required-release event.")
Path(target).write_text(json.dumps(sanitized), encoding="utf-8")
PY
if [[ "$1" == --preflight ]]; then
  echo 'Exact candidate, event parents and full release ancestry verified.'
  exit 0
fi
[[ -f "$1" ]] || fail 'Missing required release step file.'
tree="$(git rev-parse HEAD^{tree})"
status=0
GITHUB_EVENT_PATH="$report_event" BASE2_REQUIRED_SOURCE_COMMIT="$head" BASE2_REQUIRED_SOURCE_TREE="$tree" \
  bash --noprofile --norc -e -o pipefail "$1" || status=$?
[[ "$(git rev-parse HEAD)" == "$head" &&
   "$(git rev-parse HEAD^{tree})" == "$tree" &&
   "$(git rev-parse --is-shallow-repository)" == false ]] || fail 'Required release history or source changed during execution.'
git merge-base --is-ancestor "$base" "$head" || fail 'Required release ancestry was lost during execution.'
exit "$status"
