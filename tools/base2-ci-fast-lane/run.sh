#!/usr/bin/env bash
# Explicit isolated entry point only. Not a release verdict.
set -euo pipefail
umask 077
[[ $# -eq 3 ]] || { echo "usage: $0 EXPECTED_HEAD EXPECTED_BASE DJANGO_PYTHON" >&2; exit 2; }
[[ "$1" == "$GITHUB_SHA" && "$2" =~ ^[0-9a-f]{40}$ ]] || exit 2
# Do not install browsers or build anything until both cheap source-bound checks pass.
if ! python3 tools/base2-cheap-preflight/preflight.py --head "$1" --base "$2" --django-python "$3"; then
  echo 'shared-browser=blocked-by-cheap-preflight' >&2
  exit 1
fi
# The opt-in job provides dependencies, pins Node and owned fonts; no extra fallback builds.
BASE2_SHADOW_BROWSER_SCOPE=full bash tools/frontend-shared-preview-shadow/qualify.sh --shared-only
