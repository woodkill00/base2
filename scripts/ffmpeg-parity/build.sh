#!/usr/bin/env bash
# Build-only AMD64 validation; binary export is local to the runner and never uploaded.
set -euo pipefail
umask 077
if [[ $# -lt 2 || $# -gt 3 || ( $# == 3 && $3 != --prepare-only && $3 != --font-stack-only ) ]]; then
  echo "usage: $0 EVIDENCE_DIR LOCAL_BIN_DIR [--prepare-only|--font-stack-only]" >&2
  exit 2
fi
mode=${3:-full}
if [[ "$mode" == --font-stack-only && ${BASE2_FFMPEG_VARIANT:-baseline} != fontconfig-libxml2 ]]; then
  echo "Font-stack trial requires the authenticated libxml2 variant" >&2; exit 2
fi
scripts="$(cd -- "$(dirname -- "$0")" && pwd -P)"
mkdir -p -- "$1"
evidence="$(cd -- "$1" && pwd -P)"
bin="$(realpath -m -- "$2")"
if [[ "$bin" == "$evidence" || "$bin" == "$evidence/"* || "$evidence" == "$bin/"* ]]; then
  echo "Keep local binary output separate from uploadable evidence." >&2
  exit 2
fi
if [[ $# == 2 ]]; then
  if [[ -e "$bin" ]]; then
    [[ -d "$bin" && -z "$(find "$bin" -mindepth 1 -print -quit)" ]] || {
      echo "Binary output must be a new or empty directory." >&2; exit 2;
    }
  else
    mkdir -p -- "$bin"
  fi
fi
d="$(mktemp -d)"
trap 'rm -rf -- "$d"' EXIT
cd -- "$d"
mkdir attest context context/verified
export GNUPGHOME="$d/gnupg"
mkdir -m 700 -- "$GNUPGHOME"
export GIT_TERMINAL_PROMPT=0
fetch() { curl --proto '=https' --proto-redir '=https' --max-time 80 --retry 1 -fsSL "$1" -o "$2"; }
signed() {
  local url="$1" name="$2" key="$3" fp="$4" hash="$5"
  echo "Downloading official release $name"
  if ! fetch "$url" "attest/$name" || ! fetch "$url.asc" "attest/$name.asc"; then
    if [[ "$name" != openssl-3.5.10.tar.gz ]]; then return 1; fi
    # Publisher-controlled redirect to the same GitHub release, avoiding stale CDN entries.
    url="https://www.openssl.org/source/$name"
    fetch "$url" "attest/$name"
    fetch "$url.asc" "attest/$name.asc"
  fi
  fetch "$key" "attest/$name.key.asc"
  if [ "$hash" = release ]; then
    fetch "$url.sha256" "attest/$name.sha256"
    hash="$(cut -d' ' -f1 "attest/$name.sha256")"
  fi
  [[ "$hash" =~ ^[a-f0-9]{64}$ ]]
  printf '%s  %s\n' "$hash" "attest/$name" | sha256sum --strict -c -
  gpg --batch --dearmor --yes --output "attest/$name.key.gpg" "attest/$name.key.asc"
  gpg --batch --no-default-keyring --keyring "$d/attest/$name.key.gpg" --status-fd 1 --verify "attest/$name.asc" "attest/$name" > "attest/$name.signature"
  awk -v f="$fp" '$2=="VALIDSIG" && ($3==f || $12==f){v++} $2 ~ /^(BADSIG|EXPSIG|EXPKEYSIG|REVKEYSIG|ERRSIG|KEYREVOKED)$/ { b++ } END { exit !(v==1&&!b) }' "attest/$name.signature"
}
progress() { printf "BASE2_PROGRESS %s %s\n" "$1" "$2"; }
launch_sha=5a8b545e932da0dca1e0a3ba17f648b89848b51b
ffmpeg_release=${BASE2_FFMPEG_RELEASE:-9.0.3}
case "$ffmpeg_release" in
  9.0.3) ffmpeg_sha=ca9648b3add91f598ae8fecdddc18d8e58adc210efff22fd14a3ed39664aa7da ;;
  9.1)
    test "${BASE2_FFMPEG_VARIANT:-baseline}" = fontconfig-link-verified
    ffmpeg_sha=1a4d394ae63d190a526cd052eb4415c156b5c5e2df37efab41a7de0b8fde2433 ;;
  *) echo 'Unknown FFmpeg source pin' >&2; exit 2 ;;
esac
backport=${BASE2_FFMPEG_BACKPORT:-stock}
case "$backport:$ffmpeg_release:$mode" in
  stock:*) build_target=parity-export ;;
  exact-source:9.1:--font-stack-only) echo 'Backport cannot build only the font stack' >&2; exit 2 ;;
  exact-source:9.1:*) build_target=source-release-candidate-export ;;
  *) echo 'Unsupported FFmpeg backport selection' >&2; exit 2 ;;
esac
ffmpeg_archive="ffmpeg-$ffmpeg_release.tar.xz"
progress verify-ffmpeg-source started
signed "https://ffmpeg.org/releases/$ffmpeg_archive" "$ffmpeg_archive" https://ffmpeg.org/ffmpeg-devel.asc FCF986EA15E6E293A5644F10B4322F04D67658D8 "$ffmpeg_sha"
progress verify-ffmpeg-source completed
progress verify-openssl-source started
signed https://github.com/openssl/openssl/releases/download/openssl-3.5.10/openssl-3.5.10.tar.gz openssl-3.5.10.tar.gz https://openssl-library.org/source/pubkeys.asc B146647E45A7B33947AB226B2A2C87D161692D40 809c73022dfbda5dc7c6c6908cb838d59cbbace61c02f4e6b5cbf0b3c456ca03
progress verify-openssl-source completed
progress prepare-recipe started
cp attest/*.signature "$evidence/"
mv "attest/$ffmpeg_archive" attest/openssl-3.5.10.tar.gz context/verified/
(cd context/verified && sha256sum -- *) > "$evidence/signed-sources.sha256"
git init -q recipe
timeout 120s git -C recipe -c fetch.fsckObjects=true -c protocol.file.allow=never fetch -q --depth=1 \
  https://github.com/wader/static-ffmpeg.git "$launch_sha"
git -C recipe checkout -q --detach "$launch_sha"
test "$(git -C recipe rev-parse HEAD)" = "$launch_sha"
printf '%s\n' "$launch_sha" > "$evidence/upstream-commit.txt"
python3 "$scripts/transform.py" > "$evidence/recipe-check.log"
case "${BASE2_FFMPEG_VARIANT:-baseline}" in
  baseline) ;;
  fontconfig-libxml2|fontconfig-link-verified)
    name=fontconfig-2.17.1.tar.xz
    fetch "https://gitlab.freedesktop.org/api/v4/projects/890/packages/generic/fontconfig/2.17.1/$name" "context/verified/$name"
    printf '%s  %s\n' 9f5cae93f4fffc1fbc05ae99cdfc708cd60dfd6612ffc0512827025c026fa541 "context/verified/$name" | sha256sum --strict -c -
    (cd context/verified && sha256sum "$name") >> "$evidence/signed-sources.sha256"
    python3 "$scripts/fontconfig_variant.py"
    ;;
  *) echo "Unknown FFmpeg build variant" >&2; exit 2 ;;
esac

expected_license=7680014da05e351ef9f0ebb11d6c101a85f061db
test "$(git -C recipe rev-parse HEAD:LICENSE)" = "$expected_license"
cp recipe/LICENSE "$evidence/LICENSE.upstream-static-ffmpeg"
cp Dockerfile.supported "$evidence/"
cp Dockerfile.candidate context/Dockerfile
cp recipe/checkelf recipe/checkdupsym "$scripts/check-cargo-lock.py" "$scripts/patch-xavs2.py" "$scripts/project_configure_failure.py" context/
if [[ "$mode" == --font-stack-only ]]; then
  bash "$scripts/freetype_inputs.sh" context/verified/freetype
  cp "$scripts/freetype_patch_build.sh" context/
  python3 "$scripts/freetype_variant.py" context/Dockerfile context/Dockerfile.font-stack --component
  printf '%s  %s\n' 901850fa754a4fafbdaf3ba891d55c216e8d0cce5ff3db69a255915a953c8c2c context/Dockerfile.font-stack | sha256sum -c -
  cp context/Dockerfile.font-stack "$evidence/"
  progress prepare-recipe completed
  progress font-stack-compile started
  docker buildx build --platform linux/amd64 --target builder --progress plain \
    --file context/Dockerfile.font-stack "$d/context" 2>&1
  progress font-stack-compile completed
  exit 0
fi
if [[ ${BASE2_FFMPEG_VARIANT:-baseline} == fontconfig-link-verified ]]; then
  bash "$scripts/freetype_inputs.sh" context/verified/freetype
  cp "$scripts/"{freetype_patch_build.sh,link_with_map.sh,link_receipt.py,link_origins.py} context/
  python3 "$scripts/freetype_variant.py" context/Dockerfile context/Dockerfile.link-verified
  mv context/Dockerfile.link-verified context/Dockerfile
  cp "$scripts/jpeg-xl-layer.sh" context/
  python3 "$scripts/jpeg_xl_variant.py" context/Dockerfile
  (cd context && printf '%s  %s\n' b684c3acbdebeacc5f4b26d8d5b2abd492dfea83738ecff53db0d2288fdafe69 jpeg-xl-layer.sh | sha256sum -c -)
  (cd context && sha256sum jpeg-xl-layer.sh) > "$evidence/jpeg-xl-inputs.sha256"
fi
if [[ "$ffmpeg_release" == 9.1 ]]; then
  python3 "$scripts/ffmpeg_91_variant.py" context/Dockerfile
fi
if [[ "$backport" == exact-source ]]; then
  cp "$scripts/ffmpeg_91_backport.patch" context/verified/ffmpeg-base2-backport.patch
  cp "$scripts/ffmpeg_91_backport_source.sh" context/apply-backport.sh
  python3 "$scripts/ffmpeg_91_backport_variant.py" context/Dockerfile \
    context/verified/ffmpeg-base2-backport.patch context/apply-backport.sh
fi
cp context/Dockerfile "$evidence/Dockerfile.candidate"
(cd context && sha256sum Dockerfile checkelf checkdupsym check-cargo-lock.py patch-xavs2.py project_configure_failure.py) > "$evidence/build-context.sha256"
python3 "$scripts/parity_validator.py" --check-recipe-only --recipe "$evidence/Dockerfile.candidate"
progress prepare-recipe completed
if [[ $# == 3 ]]; then
  cat "$evidence/recipe-check.log"
  exit 0
fi

# No server credentials, auth builds, registry operations, or remote caches.
progress container-build started
docker buildx version
docker buildx build --platform linux/amd64 --target "$build_target" --progress plain \
  --provenance=false --output "type=local,dest=$bin" \
  "$d/context" 2>&1
progress container-build completed
progress record-local-binaries started
test -x "$bin/ffmpeg" && test -x "$bin/ffprobe"
cp "$bin/versions.json" "$evidence/"
if [[ "$backport" == exact-source ]]; then
  cp "$bin/ffmpeg-source-provenance.json" "$evidence/"
  (cd context && sha256sum apply-backport.sh verified/ffmpeg-base2-backport.patch) \
    >> "$evidence/build-context.sha256"
fi
if [[ ${BASE2_FFMPEG_VARIANT:-baseline} != baseline ]]; then
  cp "$bin/ffmpeg-static-xml.json" "$evidence/"
fi
if [[ ${BASE2_FFMPEG_VARIANT:-baseline} == fontconfig-link-verified ]]; then
  cp "$bin/"{ffmpeg.link.json,ffprobe.link.json,linked-origins.json} "$evidence/"
  (cd context && sha256sum freetype_patch_build.sh link_with_map.sh link_receipt.py link_origins.py verified/freetype/Alpine.sha512) \
    >> "$evidence/build-context.sha256"
fi
(cd "$bin" && sha256sum ffmpeg ffprobe versions.json) > "$evidence/output.sha256"
"$bin/ffmpeg" -hide_banner -buildconf > "$evidence/buildconf.txt" 2>&1
"$bin/ffmpeg" -hide_banner -protocols > "$evidence/protocols.txt" 2>&1
progress record-local-binaries completed
