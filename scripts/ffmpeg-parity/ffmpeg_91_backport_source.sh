#!/bin/sh
# Hardened source admission only; this script never configures or compiles FFmpeg.
set -eu
umask 077
fail() { printf 'BASE2_FFMPEG_SOURCE stage=%s status=blocked\n' "$1" >&2; exit 2; }
[ "$#" -eq 2 ] || fail arguments
patch=$1
receipt=$2
case "$patch" in /*) ;; *) fail patch-path ;; esac
case "$receipt" in /*) ;; *) fail receipt-path ;; esac
[ -f "$patch" ] && [ ! -L "$patch" ] || fail patch-path
[ ! -e "$receipt" ] && [ ! -L "$receipt" ] || fail receipt-not-fresh
[ "$(cat FF_VERSION)" = 9.1 ] || fail original-version
prefix=215fe581e8395eee6448b3ad0ca75c2947c35e1ee090199961318f809e1901be
printf '%s  %s\n' "$prefix" "$patch" | sha256sum -c --status - || fail patch-digest
folder=$(mktemp -d /tmp/base2-ffmpeg-source-index.XXXXXXXX) || fail index
cleanup() {
    case "$folder" in
        /tmp/base2-ffmpeg-source-index.*)
            [ ! -L "$folder" ] || return 2
            rm -rf -- "$folder" ;;
        *) return 2 ;;
    esac
}
trap 'rc=$?; trap - EXIT; cleanup || fail index-cleanup; exit "$rc"' EXIT
unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE GIT_COMMON_DIR GIT_OBJECT_DIRECTORY GIT_ALTERNATE_OBJECT_DIRECTORIES \
      GIT_SHALLOW_FILE GIT_CONFIG_SYSTEM GIT_CONFIG_PARAMETERS GIT_ATTR_SOURCE
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 GIT_ALLOW_PROTOCOL='' GIT_TERMINAL_PROMPT=0
export GIT_NO_REPLACE_OBJECTS=1 GIT_CONFIG_COUNT=0
git -c init.templateDir= init -q --bare "$folder" || fail index
export GIT_DIR="$folder" GIT_WORK_TREE="$PWD"
git add -f -A -- . || fail original-index
[ "$(git write-tree)" = f7c541fce88c583d7ccf0deb4be0d0bf7dfb82dc ] || fail original-tree
git apply --index --check -- "$patch" || fail patch-check
git apply --index -- "$patch" || fail patch-apply
[ "$(git write-tree)" = c9ec4607ce2763004210320e972974b35f273874 ] || fail patched-tree
unset GIT_DIR GIT_WORK_TREE
[ "$(cat FF_VERSION)" = 9.1 ] && [ "$(sh ffbuild/version.sh .)" = 9.1 ] || fail patched-version
# Separate science/audit output, not FFmpeg/packager/scanner metadata.
(
  set -C
  printf '%s\n' '{"schemaVersion":1,"kind":"base2-ffmpeg-source-candidate","sourceVersion":"9.1","sourceSha256":"1a4d394ae63d190a526cd052eb4415c156b5c5e2df37efab41a7de0b8fde2433","upstreamFixCount":10,"patchSha256":"215fe581e8395eee6448b3ad0ca75c2947c35e1ee090199961318f809e1901be","originalTree":"f7c541fce88c583d7ccf0deb4be0d0bf7dfb82dc","patchedTree":"c9ec4607ce2763004210320e972974b35f273874","configureSha256":"944c7c5b69b6a655ba2ce5d55267cebd8821e7127ea696aeffc95904845299ac","productionApproved":false}' > "$receipt"
) || fail provenance-write
printf '%s\n' 'BASE2_PROGRESS source-backport-verified completed'
