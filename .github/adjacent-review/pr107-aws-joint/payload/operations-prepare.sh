set -Eeuo pipefail
stage=history-path
trap 'rc=$?; printf "::error::Operations early preflight failed: stage=%s exit=%s\n" "$stage" "$rc"' ERR
[[ "$PWD" == "$GITHUB_WORKSPACE" && "$RUNNER_TEMP" == /home/runner/work/_temp ]]
snapshot="$RUNNER_TEMP/base2-visual-history.git"
[[ ! -e "$snapshot" && ! -L "$snapshot" ]]
stage=exact-checkout
head=$(git rev-parse HEAD)
tree=$(git rev-parse 'HEAD^{tree}')
[[ "$head" == 7029f5b8ea823f53f56b48bdc2985401a4ea6f54 && "$tree" == 7e722d12e51be117bae501cdfce420f2b3b82945 ]]
[[ "$(git rev-parse --is-shallow-repository)" == false ]]
stage=clone-full-visual-history
git clone --bare --no-local --no-tags "$GITHUB_WORKSPACE" "$snapshot"
[[ ! -e "$snapshot/objects/info/alternates" && ! -e "$snapshot/shallow" && ! -e "$snapshot/visual-review-shallow" ]]
git --git-dir="$snapshot" update-ref --no-deref HEAD "$head"
git --git-dir="$snapshot" config core.bare false
cp "$(git rev-parse --git-path index)" "$snapshot/index"
stage=history-index-binding
actual_index="$(git ls-files -s -z | sha256sum)"
snapshot_index="$(GIT_DIR="$snapshot" GIT_WORK_TREE="$GITHUB_WORKSPACE" git ls-files -s -z | sha256sum)"
[[ "$actual_index" == "$snapshot_index" ]]
stage=protected-cli-dependencies
[[ -f react-app/node_modules/@playwright/test/cli.js && ! -L react-app/node_modules/@playwright/test/cli.js ]]
[[ -f .github/operations-chrome159.config.mjs && "$(fc-match -f '%{family}' Ubuntu)" == Ubuntu ]]
stage=create-scratch-home
scratch="$(mktemp -d "$RUNNER_TEMP/base2-operations-env.XXXXXXXX")"
operations_scratch_cleanup() {
  local target=$1 temp=$2 leaf
  [[ -d "$temp" && ! -L "$temp" && "$(realpath -e -- "$temp")" == "$temp" ]] || return 1
  leaf="${target##*/}"
  [[ "$leaf" =~ ^base2-operations-env\.[a-zA-Z0-9]+$ && "$target" == "$temp/$leaf" ]] || return 1
  [[ -d "$target" && ! -L "$target" && "$(realpath -e -- "$target")" == "$target" ]] || return 1
  [[ "$(stat -c %u -- "$target")" == "$(id -u)" && "$(stat -c %a -- "$target")" == 700 ]] || return 1
  find -P "$target" -xdev -depth -delete || return 1
  [[ ! -e "$target" && ! -L "$target" ]]
}
operations_scratch_finish() {
  local original=$?
  trap - EXIT ERR
  if ! operations_scratch_cleanup "$scratch" "$RUNNER_TEMP"; then
    printf '::error::Operations early preflight failed: stage=cleanup-scratch-home original-exit=%s\n' "$original" >&2
    (( original != 0 )) || original=2
  fi
  exit "$original"
}
trap operations_scratch_finish EXIT
stage=launcher-contract-under-cleared-environment
env -i PATH="/var/lib/base2-release-tools/node/bin:/usr/bin:/bin" HOME="$scratch" TMPDIR="$scratch" \
  CI=1 NO_COLOR=1 HUSKY=0 GITHUB_ACTIONS=true GITHUB_RUN_ID="$GITHUB_RUN_ID" \
  GITHUB_RUN_ATTEMPT="$GITHUB_RUN_ATTEMPT" ImageOS="$ImageOS" ImageVersion="$ImageVersion" \
  GIT_DIR="$snapshot" GIT_WORK_TREE="$GITHUB_WORKSPACE" GIT_NO_REPLACE_OBJECTS=1 \
  GIT_COMMON_DIR="$snapshot" GIT_OBJECT_DIRECTORY="$snapshot/objects" GIT_ALTERNATE_OBJECT_DIRECTORIES= \
  GIT_INDEX_FILE="$snapshot/index" GIT_SHALLOW_FILE="$snapshot/visual-review-shallow" \
  bash -ec '
    [[ $EUID != 0 && "$(node --version)" == v24.20.0 && "$(npm --version)" == 11.19.0 ]]
    [[ "$(git rev-parse HEAD)" == "$1" && "$(git rev-parse HEAD^{tree})" == "$2" ]]
    [[ "$(git rev-parse --show-toplevel)" == "$GIT_WORK_TREE" ]]
    [[ "$(git rev-parse --is-shallow-repository)" == false ]]
    [[ -d "$GIT_DIR" && ! -L "$GIT_DIR" && -f "$GIT_INDEX_FILE" && ! -L "$GIT_INDEX_FILE" && -d "$GIT_OBJECT_DIRECTORY" && ! -L "$GIT_OBJECT_DIRECTORY" ]]
  ' bash "$head" "$tree"
stage=dedicated-reviewed-operations-ancestry
GIT_DIR="$snapshot" GIT_WORK_TREE="$GITHUB_WORKSPACE" GIT_NO_REPLACE_OBJECTS=1 \
  GIT_COMMON_DIR="$snapshot" GIT_OBJECT_DIRECTORY="$snapshot/objects" GIT_ALTERNATE_OBJECT_DIRECTORIES= \
  GIT_INDEX_FILE="$snapshot/index" GIT_SHALLOW_FILE="$snapshot/visual-review-shallow" python3 - "$head" <<'OPS_HISTORY'
import json,pathlib,re,subprocess,sys
def need(cond):
    if not cond: raise SystemExit("Operations metadata history preflight failed")
refs=sorted(pathlib.Path(".github/visual-references/operations-chrome159").glob("sequence-operations-cancel-env-*.review.json"))
need(len(refs)==2)
for p in refs:
    need(p.is_file() and not p.is_symlink() and 0<p.stat().st_size<=32768)
    data=json.loads(p.read_bytes())
    source,tree=(data[k] for k in ("sourceCommit","sourceTree"))
    need(all(isinstance(v,str) and re.fullmatch("[0-9a-f]{40}",v) for v in (source,tree)))
    need(subprocess.check_output(["git","rev-parse",source+"^{tree}"],text=True).strip()==tree)
    subprocess.run(["git","merge-base","--is-ancestor",source,sys.argv[1]],check=True)
OPS_HISTORY
echo "Operations launcher preflight passed: cwd, pinned tools, full isolated history, exact index and two reviewed source trees"
