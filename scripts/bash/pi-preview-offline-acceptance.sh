#!/usr/bin/env bash
# Run from the Base2 root; argument is the local OpenClaw checkout.
set -euo pipefail
upstream=$(cd "${1:?supply the pinned OpenClaw checkout}" && pwd)
expected=9c6b565470f2dbb351f0a22700749a57e3260d10
[[ "$(git -C "$upstream" rev-parse HEAD)" == "$expected" ]]
git -C "$upstream" diff --quiet HEAD -- operator/scripts projects/credential-manager
export PYTHONDONTWRITEBYTECODE=1
export PYTHONPATH=".:$upstream/operator/scripts:$upstream/projects/credential-manager"
python3 -m unittest discover -s scripts/tests/conformance -p 'pi_preview*.py'
python3 -m unittest discover -s scripts/tests -p 'test_pi_preview*.py'
python3 -m unittest test_preview_health_acquisition test_preview_health_registration_fence test_preview_health_transaction test_preview_health_trust_plan test_preview_health_shared test_preview_health_inventory test_preview_health_host test_preview_health_relay test_preview_health_endpoints test_preview_health_supervisor test_preview_health_launch test_preview_health_managed test_preview_health_platform test_preview_health_installation test_preview_health_assembly
