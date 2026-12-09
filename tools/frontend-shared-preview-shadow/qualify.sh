#!/usr/bin/env bash
# Optional isolated qualification; official checks and visual thresholds are untouched.
set -euo pipefail
umask 077
root="$PWD"
mode="${1:---benchmark}"
[[ $# -le 1 && ( "$mode" == --benchmark || "$mode" == --shared-only ) ]] || exit 2
if [[ "$mode" == --shared-only ]]; then
  [[ "${BASE2_SHADOW_BROWSER_SCOPE:-}" == full && "${RUNNER_OS:-}" == Linux && "${RUNNER_ARCH:-}" == X64 ]] || exit 2
  [[ "$(dpkg-query -W -f '${Version}' fonts-ubuntu)" = 0.869+git20240321-0ubuntu1 ]] || exit 2
  [[ "$(node -p 'require("./react-app/node_modules/@playwright/test/package.json").version')" = 1.58.2 ]] || exit 2
  python3 tools/base2-ci-fast-lane/matrix_receipt.py preflight
fi
git diff --quiet && git diff --cached --quiet
[[ -z "$(git status --porcelain)" && "$(git rev-parse HEAD)" = "${GITHUB_SHA:?}" ]]
[[ "$(git rev-parse --is-shallow-repository)" = false ]]
[[ "$(node --version)" = v24.20.0 ]]
[[ "$(fc-match -f '%{family}' Ubuntu)" = Ubuntu ]]
mapfile -t unexpected < <(compgen -e | grep '^VITE_' || :)
[[ ${#unexpected[@]} -eq 0 ]]
[[ ! -e react-app/.env.local && ! -e react-app/.env.production.local ]]
profile_site=base2-obsidian
profile_layout=true
profile_volcano=true
tmp="$(mktemp -d "${RUNNER_TEMP:?}/base2-browser-reuse.XXXXXX")"
wrappers=("$root/react-app/.base2-shadow-workspace.mjs" "$root/react-app/.base2-shadow-media.mjs")
[[ ! -e "${wrappers[0]}" && ! -e "${wrappers[1]}" ]]
trap 'rm -f -- "${wrappers[@]}"; chmod -R u+w -- "$tmp"; rm -rf -- "$tmp"' EXIT
git clone --bare --local --no-tags "$root" "$tmp/history.git"
[[ ! -e "$tmp/history.git/shallow" && ! -e "$tmp/history.git/objects/info/alternates" ]]
git --git-dir="$tmp/history.git" update-ref --no-deref HEAD "$GITHUB_SHA"
git --git-dir="$tmp/history.git" config core.bare false
cp "$(git rev-parse --git-path index)" "$tmp/history.git/index"
original_index="$(git ls-files -s -z | sha256sum)"
isolated_index="$(GIT_DIR="$tmp/history.git" GIT_WORK_TREE="$root" git ls-files -s -z | sha256sum)"
[[ "$original_index" = "$isolated_index" ]]
cpus=$(nproc)
scope="${BASE2_SHADOW_BROWSER_SCOPE:-compact}"
case "$scope" in
  compact) project_args=(--project=chromium-compact) ;;
  full) project_args=() ;;
  *) echo "Expected compact or full browser shadow scope." >&2; exit 2 ;;
esac
echo "Parallel browser benchmark v1, scope=$scope, available CPUs=$cpus"
run_lane() {
  local stage=$1 lane=$2 config=$3
  shift 3
  mkdir "$tmp/$stage-$lane"
  (
    cd "$root/react-app"
    GIT_DIR="$tmp/history.git" GIT_WORK_TREE="$root" GIT_NO_REPLACE_OBJECTS=1 \
      GIT_COMMON_DIR="$tmp/history.git" GIT_OBJECT_DIRECTORY="$tmp/history.git/objects" \
      GIT_ALTERNATE_OBJECT_DIRECTORIES= GIT_INDEX_FILE="$tmp/history.git/index" \
      GIT_SHALLOW_FILE="$tmp/history.git/visual-review-shallow" DEBUG=pw:webserver PLAYWRIGHT_JSON_OUTPUT_FILE="$tmp/$stage-$lane.json" \
      npm exec playwright -- test --config="$config" "${project_args[@]}" \
      --reporter=line,json --output="$tmp/$stage-$lane" "$@"
  ) > "$tmp/$stage-$lane.log" 2>&1
}
show() {
  local stage=$1 lane=$2
  echo "--- $stage $lane ---"
  # Tail first-failure logs only, never dump an environment or raw full report.
  grep -E "Error:|needs an independently approved reference|required pixels|Starting WebServer process" "$tmp/$stage-$lane.log" | cut -c1-380 | head -20 || :
  tail -20 "$tmp/$stage-$lane.log"
}
if [[ "$mode" == --benchmark ]]; then
  begin="$(date +%s)"
  if ! run_lane serial workspace playwright.workspace-release.config.mjs; then
    show serial workspace; exit 1
  fi
  serial_workspace="$(date +%s)"
  if ! run_lane serial media playwright.media-release.config.mjs; then
    show serial media; exit 1
  fi
  serial_media="$(date +%s)"
  echo "Official baseline passed serially; workspace=$((serial_workspace-begin))s media=$((serial_media-serial_workspace))s"
  for lane in workspace media; do
    test "$(grep -c 'Starting WebServer process.*npm run build' "$tmp/serial-$lane.log")" -eq 1
  done
fi
parallel_start="$(date +%s)"
(
  cd "$root/react-app"
  VITE_SITE_PROFILE="$profile_site" VITE_LAYOUT109_PREVIEW="$profile_layout" \
    VITE_VOLCANO110_PREVIEW="$profile_volcano" npm run build
)
build_done="$(date +%s)"
python3 -m scripts.python.frontend_build_reuse package "$root/react-app/build" "$tmp/bundle"
python3 -m scripts.python.frontend_build_reuse consume "$tmp/bundle" entrypoints
python3 -m scripts.python.frontend_build_reuse consume "$tmp/bundle" inventory
python3 - "$tmp" <<'PY'
import hashlib, json, os, sys, tarfile
from pathlib import Path
from scripts.python.frontend_build_reuse import inventory

p = Path(sys.argv[1])
archive = p / "bundle/frontend.tar.gz"
record = json.loads((p / "bundle/build.json").read_bytes())
with archive.open("rb") as source:
    digest = "sha256:" + hashlib.file_digest(source, "sha256").hexdigest()
assert digest == record["build"]["artifactDigest"]
# Supplement the original same-run #98 receipt with the exact required
# visual build profile; consumers verify independent extracted bytes.
profile = {"site": "base2-obsidian", "layout": True, "volcano": True}
bound = {"profile": profile, "build": record, "artifactSha256": digest}
(p / "profile.json").write_text(json.dumps(bound, sort_keys=True) + "\n")
expected, _ = inventory(archive)
for lane in ("workspace", "media"):
    dest = p / (lane + "-dist")
    dest.mkdir(0o700)
    with tarfile.open(archive, "r:gz") as stream:
        stream.extractall(dest, filter="data")
    actual = {f.relative_to(dest).as_posix() for f in dest.rglob("*") if f.is_file()}
    assert actual == expected
    for member in sorted(expected):
        f = dest / member
        assert not f.is_symlink()
        f.chmod(0o400)
    for directory in sorted((f for f in dest.rglob("*") if f.is_dir()), reverse=True):
        directory.chmod(0o500)
    dest.chmod(0o500)
with tarfile.open(archive, "r:gz") as stream:
    for item in stream:
        data = stream.extractfile(item).read()
        assert all((p / f"{lane}-dist" / item.name).read_bytes() == data
                   for lane in ("workspace", "media"))
PY
for index in 0 1; do
  if [[ "$index" = 0 ]]; then lane=workspace; else lane=media; fi
  cat > "${wrappers[index]}" <<WRAPPER
import official from './playwright.$lane-release.config.mjs';
import { withVerifiedPreview } from '../tools/frontend-shared-preview-shadow/preview-config.mjs';
export default withVerifiedPreview(official, '$lane', process.env.BASE2_PROVEN_DIST, process.env.RUNNER_TEMP);
WRAPPER
done
bundle_done="$(date +%s)"
BASE2_PROVEN_DIST="$tmp/workspace-dist" run_lane shared workspace .base2-shadow-workspace.mjs &
work_pid=$!
BASE2_PROVEN_DIST="$tmp/media-dist" run_lane shared media .base2-shadow-media.mjs &
media_pid=$!
work_exit=0; media_exit=0
wait "$work_pid" || work_exit=$?
wait "$media_pid" || media_exit=$?
end="$(date +%s)"
if [[ "$work_exit" -ne 0 || "$media_exit" -ne 0 ]]; then
  if [[ "$mode" == --shared-only && -n "${BASE2_ADVISORY_PROJECTION:-}" ]]; then
    python3 tools/base2-ci-fast-lane/advisory_receipt.py failure "$BASE2_ADVISORY_PROJECTION" \
      "$tmp/shared-workspace.json" "$tmp/shared-media.json"
  elif [[ "$mode" == --benchmark ]]; then
    show shared workspace; show shared media
  fi
  exit 1
fi
python3 - "$tmp" "$mode" <<'PY'
import json, sys, tarfile
from pathlib import Path

p = Path(sys.argv[1])
def cases(path):
    report = json.loads(path.read_bytes())
    assert not report["errors"] and report["stats"]["unexpected"] == 0
    keys = {}
    def collect(node, titles):
        scope = (*titles, node.get("title"))
        for spec in node.get("specs", []):
            for t in spec["tests"]:
                key = (scope, spec["title"], t["projectName"])
                assert key not in keys
                result = tuple(r["status"] for r in t["results"])
                keys[key] = (t["status"], result)
        for child in node.get("suites", []):
            collect(child, scope)
    for node in report["suites"]:
        collect(node, ())
    assert len(keys) >= 2 and any("passed" in outcome[1] for outcome in keys.values())
    return keys
with tarfile.open(p / "bundle/frontend.tar.gz", "r:gz") as archive:
    for member in archive:
        data = archive.extractfile(member).read()
        for lane in ("workspace", "media"):
            assert (p / (lane + "-dist") / member.name).read_bytes() == data
if sys.argv[2] == "--benchmark":
    for lane in ("workspace", "media"):
        cold, shared = (cases(p / f"{kind}-{lane}.json") for kind in ("serial", "shared"))
        assert cold == shared, "scenario inventory or verdict changed"
        print(f"{lane}: identical scenario identities and verdicts, {len(shared)} cases")
PY
for lane in workspace media; do
  test "$(grep -c 'Starting WebServer process.*vite preview.*outDir' "$tmp/shared-$lane.log")" -eq 1
  if grep -q 'Starting WebServer process.*npm run build' "$tmp/shared-$lane.log"; then
    echo "Unexpected repeated build in shared browser lane: $lane" >&2
    exit 1
  fi
done
if [[ "$mode" == --benchmark ]]; then
  echo "Browser comparison: serial 2 builds + official cases=$((serial_media-begin))s, parallel 1 build + package verification + official cases=$((end-parallel_start))s; shared build=$((build_done-parallel_start))s, package and extraction audit=$((bundle_done-build_done))s"
else
  if [[ -n "${BASE2_ADVISORY_PROJECTION:-}" ]]; then
    python3 tools/base2-ci-fast-lane/matrix_receipt.py report "$tmp/shared-workspace.json" \
      "$tmp/shared-media.json" "$tmp/profile.json" > "$tmp/validated.json"
    mv -- "$tmp/validated.json" "$BASE2_ADVISORY_PROJECTION"
  else
    python3 tools/base2-ci-fast-lane/matrix_receipt.py report "$tmp/shared-workspace.json" "$tmp/shared-media.json" "$tmp/profile.json"
  fi
fi
