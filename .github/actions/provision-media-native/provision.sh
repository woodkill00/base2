#!/usr/bin/env bash
# Call as a remote composite action pinned to a reviewed protected commit,
# before the release job checks out or runs code from its candidate.
set -euo pipefail
umask 077
stage=host
trap 'rc=$?; printf "::error::Media provisioning stage=%s line=%s exit=%s\n" "$stage" "$LINENO" "$rc"' ERR
source /etc/os-release
[[ ${RUNNER_ENVIRONMENT:-} == github-hosted && "$ID" == ubuntu && "$VERSION_ID" == 24.04 &&
   "$(uname -m)" == x86_64 && $EUID != 0 && ${GITHUB_ACTIONS:-} == true ]]
[[ "$(cat /sys/module/apparmor/parameters/enabled)" == Y &&
   "$(cat /proc/sys/kernel/apparmor_restrict_unprivileged_userns)" == 1 ]]
sudo -n grep -E '^chrome \([a-z]+\)$' /sys/kernel/security/apparmor/profiles
src="$(realpath -- "$(dirname -- "${BASH_SOURCE[0]}")/../../release-tools")"
installer=26bd1425c3aa2ef2c52817ebfd700b3c51d2df4cdc8faebbbc7507b66d7fd091
launcher=b3c66c44bb93ebc57920161d54e057db1566da7a95433ef92d2295ad102d997e
guard=a7cf7adad9696599fa18fa5934a056acbb932f31a9403fcae6d6c26ed03b1664
stage=verify-reviewed-tool-bytes
printf '%s  %s\n' "$installer" "$src/install-media-native-tools" "$launcher" "$src/media-native-launcher" "$guard" "$src/media-native-guard.cjs" | sha256sum -c -
d=$(mktemp -d "$RUNNER_TEMP/base2-media-stage.XXXXXXXX")
root=''
cleanup() {
  local rc=$? bad=0
  if [[ "$root" == /var/lib/.base2-media-provision.* && ! -L "$root" ]]; then
    sudo -n rm -rf -- "$root" || bad=1
    test ! -e "$root" || bad=1
  fi
  [[ "$d" == "$RUNNER_TEMP"/base2-media-stage.* && ! -L "$d" ]] && rm -rf -- "$d" || bad=1
  printf 'Media setup cleanup exit=%s\n' "$bad"
  if (( rc == 0 && bad != 0 )); then exit 2; fi
}
trap cleanup EXIT
fetch_exact() {
  local url=$1 path=$2 limit=$3 code
  code=$(curl --proto '=https' --fail --silent --show-error --max-time 60 --max-filesize "$limit" -o "$path" -w '%{http_code}' "$url")
  printf '%s returned HTTP %s\n' "$stage" "$code"
  [[ "$code" == 200 ]]
}
stage=download-pinned-chrome
fetch_exact https://dl.google.com/linux/chrome/deb/pool/main/g/google-chrome-stable/google-chrome-stable_159.0.8154.58-1_amd64.deb "$d/chrome.deb" 151925020
stage=download-pinned-node
fetch_exact https://nodejs.org/dist/v24.20.0/node-v24.20.0-linux-x64.tar.xz "$d/node.tar.xz" 75000000
stage=install-protected-reviewed-tools
root=$(sudo -n mktemp -d /var/lib/.base2-media-provision.XXXXXXXX)
sudo -n install -m 0600 -- "$src/install-media-native-tools" "$src/media-native-launcher" "$src/media-native-guard.cjs" "$d/chrome.deb" "$d/node.tar.xz" "$root/"
printf '%s  %s\n' "$installer" "$root/install-media-native-tools" | sudo -n sha256sum -c -
sudo -n bash "$root/install-media-native-tools" "$root" "$root/node.tar.xz" "$root/chrome.deb" "$launcher" "$guard"
stage=verify-staged-node-as-job-user
[[ "$(/var/lib/base2-release-tools/node/bin/node --version)" == v24.20.0 ]]
[[ "$(PATH=/var/lib/base2-release-tools/node/bin:/usr/bin:/bin npm --version)" == 11.19.0 ]]
