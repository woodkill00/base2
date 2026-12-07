#!/usr/bin/env bash
# Select the exact successful producer independently of the consumer's attempt.
set -euo pipefail
reject() { printf 'Frontend build reuse blocked: %s\n' "$1" >&2; exit 1; }
producer="${BASE2_PRODUCER_ATTEMPT:-}"
consumer="${GITHUB_RUN_ATTEMPT:-}"
artifact="${BASE2_PRODUCER_ARTIFACT_ID:-}"
digest="${BASE2_PRODUCER_ARTIFACT_DIGEST:-}"
bundle_sha="${BASE2_PRODUCER_BUNDLE_SHA:-}"
receipt_sha="${BASE2_PRODUCER_RECEIPT_SHA:-}"
[[ "$producer" =~ ^[1-9][0-9]{0,2}$ && "$consumer" =~ ^[1-9][0-9]{0,2}$ ]] ||
  reject 'missing or invalid build/consumer attempt'
(( producer <= consumer )) || reject 'build attempt is newer than consumer'
[[ "$artifact" =~ ^[1-9][0-9]{0,19}$ && "$digest" =~ ^[0-9a-f]{64}$ ]] ||
  reject 'missing or invalid immutable artifact identity'
[[ "$bundle_sha" =~ ^[0-9a-f]{64}$ && "$receipt_sha" =~ ^[0-9a-f]{64}$ ]] ||
  reject 'missing producer bundle digests'
if [[ "$#" == "1" && "$1" == "--validate" ]]; then
  printf 'Bound frontend build artifact %s (%s), producer attempt %s, consumer attempt %s.\n'     "$artifact" "$digest" "$producer" "$consumer"
  exit 0
fi
[[ "$#" == "2" ]] || reject 'invalid consumer arguments'
[[ "$2" == "entrypoints" || "$2" == "inventory" ]] || reject 'unsupported consumer'
for member in frontend.tar.gz build.json; do
  file="$1/$member"
  [[ -f "$file" && ! -L "$file" ]] || reject 'build member missing or not a regular file'
  size="$(stat -c %s -- "$file")"
  expected="$bundle_sha"
  limit=536870912
  if [[ "$member" == "build.json" ]]; then
    expected="$receipt_sha"
    limit=1048576
  fi
  [[ "$size" =~ ^[0-9]{1,10}$ ]] && (( size > 0 && size <= limit )) ||
    reject 'build member exceeds the validation budget'
  actual="$(sha256sum -- "$file")"
  [[ "${actual%% *}" == "$expected" ]] || reject 'downloaded build bytes differ from producer'
done
# Rebind only this validation process. The consumer's real attempt remains in
# the workflow job receipt/log. The native validator still checks the same run,
# exact source/tree, inputs, toolchain, trust scope and hash of the actual tarball.
GITHUB_RUN_ATTEMPT="$producer" python3 -m scripts.python.frontend_build_reuse consume "$1" "$2"
