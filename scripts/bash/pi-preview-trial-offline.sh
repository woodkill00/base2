#!/usr/bin/env bash
# Synthetic paired observation only. No provider or workstation enrollment.
set -euo pipefail
cd "$(dirname -- "$0")/../.."
[[ $# == 1 ]]
upstream=$(cd "$1" && pwd)
[[ "$(git -C "$upstream" rev-parse HEAD)" == 9c6b565470f2dbb351f0a22700749a57e3260d10 ]]
git -C "$upstream" diff --quiet HEAD -- operator/scripts projects/credential-manager
export PYTHONDONTWRITEBYTECODE=1
export PYTHONPATH=".:$upstream/operator/scripts:$upstream/projects/credential-manager:scripts/tests/conformance"
exec timeout --kill-after=5s 60s python3 -m unittest pi_preview_managed.ManagedProfile.test_trial
