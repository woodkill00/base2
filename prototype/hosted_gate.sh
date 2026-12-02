#!/usr/bin/env bash
# Private research prototype. Install the reviewed tool in a checkout separate from candidate.
set -euo pipefail
umask 077
proto="$(CDPATH='' cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [[ $# != 4 ]]; then echo '{"overallStatus":"incomplete","diagnostic":"usage"}'; exit 2; fi
mode="$1"; repo="$(realpath -- "$2")"; sha="$3"; public="$4"
fail() { printf '{"overallStatus":"incomplete","diagnostic":"%s"}\n' "$1"; exit 2; }
[[ -d "$public" && ! -L "$public" ]] || fail progress_destination
cd "$repo"
[[ "$sha" =~ ^[a-f0-9]{40}$ ]] || fail source_admission
run="$(mktemp -d)"
reviewed="$run/reviewed"
install -d -m 700 "$reviewed"
if ! git show "$sha:scripts/config/complete-gate-v1.json" > "$reviewed/complete-gate-v1.json" 2>/dev/null ||
   ! git show "$sha:scripts/python/run_complete_gate.py" > "$reviewed/run_complete_gate.py" 2>/dev/null ||
   ! git show "$sha:scripts/bash/complete-gate.sh" > "$reviewed/complete-gate.sh" 2>/dev/null; then
  fail source_admission
fi
export BASE2_GATE_REVIEWED_DIR="$reviewed"
python3 "$proto/project_receipt.py" --repo "$repo" --expected-sha "$sha" >/dev/null || fail source_admission
for tool in git python3 node npm openssl bash timeout; do
  command -v "$tool" >/dev/null || fail missing_tool
done
version_ok() {
  local actual="$1" floor="$2" smallest
  [[ "$actual" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || return 1
  smallest="$(printf '%s\n%s\n' "$actual" "$floor" | sort -V | head -1)"
  [[ "$smallest" == "$floor" ]]
}
node_version="$(node --version)"
npm_version="$(npm --version)"
version_ok "${node_version#v}" "24.20.0" && version_ok "$npm_version" "11.10.0" || fail node_runtime_unavailable
case "$mode" in
  --preflight|--full) ;;
  *) fail unsupported_mode ;;
esac
command -v docker >/dev/null || fail missing_docker
docker info >/dev/null 2>&1 || fail docker_daemon_unavailable
docker compose version >/dev/null 2>&1 || fail compose_unavailable
if [[ "$mode" == "--preflight" ]]; then
  printf '{"overallStatus":"preflight_passed","required":132}\n'
  exit 0
fi

# Full-run only; writable candidate is disposable, framework tools are trusted inputs.
home="$run/home"
install -d -m 700 "$home"
guarded_env=(env -i "PATH=$PATH" "HOME=$home" "LANG=C.UTF-8" "LC_ALL=C.UTF-8" "CI=true" "ENV=test")
private_phase() {
  local name="$1"; shift
  local log="$run/$name.private.log"
  printf '{"bootstrapPhase":"%s","state":"started"}\n' "$name"
  printf '{"bootstrapPhase":"%s","state":"started"}\n' "$name" >>"$public/bootstrap-progress.jsonl"
  if ! "${guarded_env[@]}" "$@" >"$log" 2>&1; then
    printf '{"bootstrapPhase":"%s","state":"failed"}\n' "$name"
    printf '{"bootstrapPhase":"%s","state":"failed"}\n' "$name" >>"$public/bootstrap-progress.jsonl"
    case "$name" in
      root_node|react_node)
        local category
        category="$(python3 "$proto/npm_failure_code.py" "$name" "$log")" || fail "$name"
        fail "$category"
        ;;
    esac
    fail "$name"
  fi
  printf '{"bootstrapPhase":"%s","state":"passed"}\n' "$name"
  printf '{"bootstrapPhase":"%s","state":"passed"}\n' "$name" >>"$public/bootstrap-progress.jsonl"
}

# The unchanged runner mandates these exact environment paths. Only mark
# test-tool roots as ignored; never blanket-exclude candidate/source changes.
exclude="$(git rev-parse --git-path info/exclude)"
printf '\n/.venv-api/\n/.venv-django/\n' >> "$exclude"
private_phase python_dependencies scripts/bash/install-python-deps.sh --skip-pip-upgrade
private_phase root_node npm ci --legacy-peer-deps
private_phase react_node npm --prefix react-app ci --legacy-peer-deps
private_phase browser_install bash -c 'cd react-app && npm exec playwright -- install --with-deps chromium firefox webkit'
private_phase approved_font bash -c 'dpkg-query -W -f "\${Version}" fonts-ubuntu | grep -Fx "0.869+git20240321-0ubuntu1" && test "$(fc-match -f "%{family}" Ubuntu)" = Ubuntu'
private_phase api_build docker build --tag base2-local-api:latest api
private_phase django_build docker build --tag base2-local-django:latest django
redis='mirror.gcr.io/library/redis@sha256:b5dee736fa6758052556cc97b5d5423177dcd8e26ce9746e6e3d58484a5a4143'
private_phase redis_pull docker pull "$redis"
private_phase redis_local_alias docker tag "$redis" redis:7.2-alpine

# No persisted receipts from other runs and no source changes allowed.
if [[ -e .artifacts/complete-gate || -e .artifacts/feature-106-repetitions ]]; then
  fail inherited_evidence
fi
python3 "$proto/project_receipt.py" --repo "$repo" --expected-sha "$sha" >/dev/null || fail dirty_after_bootstrap
private_phase repetitions .venv/bin/python digital_ocean/scripts/python/feature_106_repetitions.py
private_phase repetitions_verification .venv/bin/python digital_ocean/scripts/python/feature_106_repetitions.py --validate-existing

# The canonical manifest uses bare python3 for contract checks. Bind those
# checks to the same hash-locked interpreter used by the gate runner.
locked_path="$repo/.venv/bin:$PATH"
gate_env=(env -i "PATH=$locked_path" "HOME=$home" "LANG=C.UTF-8" "LC_ALL=C.UTF-8" "CI=true" "ENV=test")
if ! "${gate_env[@]}" python3 -c 'import jsonschema, yaml; from pathlib import Path; import sys; assert Path(sys.prefix).resolve() == (Path.cwd() / ".venv").resolve()' >"$run/gate_python.private.log" 2>&1; then
  fail locked_gate_python
fi

set +e
"${gate_env[@]}" timeout 330m scripts/bash/complete-gate.sh 2>&1 |
  tee "$run/gate.private.log" |
  python3 "$proto/project_progress.py" "$public/gate-progress.jsonl"
codes=("${PIPESTATUS[@]}")
code="${codes[0]}"
set -e
if (( codes[1] || codes[2] )); then fail progress_capture_failed; fi
if (( code == 124 )); then fail gate_timeout; fi
if (( code > 2 )); then fail gate_interrupted; fi
shopt -s nullglob
receipts=(.artifacts/complete-gate/*/result.json)
if (( ${#receipts[@]} != 1 )); then fail receipt_unavailable; fi
python3 "$proto/project_progress.py" --complete "$public/gate-progress.jsonl" || fail progress_incomplete
python3 "$proto/project_receipt.py" --repo "$repo" --expected-sha "$sha" --receipt "$repo/${receipts[0]}" --gate-exit "$code"

