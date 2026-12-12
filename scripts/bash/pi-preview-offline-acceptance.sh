#!/usr/bin/env bash
# Run from the Base2 root; argument is the local OpenClaw checkout.
set -euo pipefail
upstream=$(cd "${1:?supply the pinned OpenClaw checkout}" && pwd)
expected=260fc3b1d100bfd8673f709c957d89881c1bc74f
[[ "$(git -C "$upstream" rev-parse HEAD)" == "$expected" ]]
git -C "$upstream" diff --quiet HEAD -- operator/scripts projects/credential-manager
export PYTHONDONTWRITEBYTECODE=1
export PYTHONPATH=".:$upstream/operator/scripts:$upstream/projects/credential-manager"
python3 -m unittest discover -s scripts/tests/conformance -p 'pi_preview*.py'
python3 -m unittest discover -s scripts/tests -p 'test_pi_preview*.py'
python3 -m unittest test_preview_health_acquisition test_preview_health_registration_fence test_preview_health_transaction test_preview_health_trust_plan test_preview_health_shared test_preview_health_inventory
