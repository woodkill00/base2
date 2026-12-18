#!/usr/bin/env bash
set -euo pipefail
umask 077
stage=runner
trap 'rc=$?; printf "::error::Operations Chrome provisioning failed: stage=%s line=%s exit=%s\n" "$stage" "$LINENO" "$rc"' ERR
here=$(cd -- "$(dirname -- "$0")" && pwd -P)
case "$ImageOS/$ImageVersion/$(uname -r)" in
  ubuntu24/20261129.29.1/7.0.0-1018-aws) provider=aws ;;
  ubuntu24/20261129.29.1/7.0.0-1020-azure) provider=azure ;;
  *) echo '::error::Unknown Operations worker image/kernel; no setup started'; exit 2 ;;
esac
echo "Operations worker profile: $provider"
[[ ${RUNNER_ENVIRONMENT:-} = github-hosted && ${GITHUB_ACTIONS:-} = true && $EUID != 0 ]]
stage=verify-immutable-tools
printf '%s  %s\n' 97f4f1bd40d7ffe70a3dec6db298fd646e64e43b2f3882879957ebda84fe21a5 "$here/payload.sha256" | sha256sum -c --status -
(cd "$here/payload"; sha256sum -c --status ../payload.sha256)
root=/var/lib/base2-adjacent-tools
sudo -n test ! -e "$root"
sudo -n test ! -L "$root"
stage=stage-chrome-from-pinned-action
bash "$here/../provision-media-native/provision.sh"
stage=protected-playwright
staging=
tmp=$(mktemp -d "$RUNNER_TEMP/base2-operations-tool.XXXXXXXX")
cleanup() {
  local rc=$? bad=0
  if [[ -n "$staging" ]]; then
    if [[ "$staging" =~ ^/var/lib/\.base2-operations-stage\.[A-Za-z0-9]+$ && ! -L "$staging" ]]; then
      sudo -n rm -rf -- "$staging" || bad=1
      sudo -n test ! -e "$staging" || bad=1
    else bad=1; fi
  fi
  if [[ "$tmp" == "$RUNNER_TEMP"/base2-operations-tool.* && ! -L "$tmp" ]]; then
    rm -rf -- "$tmp" || bad=1
    test ! -e "$tmp" || bad=1
  else bad=1; fi
  echo "Operations tool setup cleanup exit=$bad"
  (( bad == 0 )) || exit 2
  exit "$rc"
}
trap cleanup EXIT
staging=$(sudo -n mktemp -d /var/lib/.base2-operations-stage.XXXXXXXX)
curl --proto '=https' -fsS --max-time 55 --max-filesize 33554432 https://registry.npmjs.org/playwright-core/-/playwright-core-1.58.2.tgz > "$tmp/core.tgz"
sudo -n chmod 0755 -- "$staging"
sudo -n install -d -m 0755 -- "$staging/bin"
sudo -n install -m 0600 -- "$tmp/core.tgz" "$here/payload/adjacent-core-stage.py" "$staging/"
printf '%s  %s\n' 2355b1a472cb1af21d35e2187e8caac3b0ec1c2497b9ec8280d5f5587b8398aa "$staging/adjacent-core-stage.py" | sudo -n sha256sum -c --status -
sudo -n python3 "$staging/adjacent-core-stage.py" "$staging/core.tgz" "$staging/playwright-core"
sudo -n chmod -R a+rX,go-w -- "$staging/playwright-core"
stage=verify-and-install-operations-launcher
while read -r digest name; do
  [[ "$digest" =~ ^[a-f0-9]{64}$ && "$name" =~ ^[a-zA-Z0-9._-]+$ ]]
  [[ "$name" != adjacent-core-stage.py ]] || continue
  mode=0644
  [[ "$name" != adjacent-native-launcher ]] || mode=0755
  sudo -n install -m "$mode" -- "$here/payload/$name" "$staging/bin/$name"
  printf '%s  %s\n' "$digest" "$staging/bin/$name" | sudo -n sha256sum -c --status -
done < "$here/payload.sha256"
stage=atomic-tools-publication
sudo -n mv -nT -- "$staging" "$root"
sudo -n test ! -e "$staging"
sudo -n test -x "$root/bin/adjacent-native-launcher"
staging=
