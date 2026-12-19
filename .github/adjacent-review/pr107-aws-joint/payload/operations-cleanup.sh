set -euo pipefail
snapshot="$RUNNER_TEMP/base2-visual-history.git"
[[ "$RUNNER_TEMP" == /home/runner/work/_temp && ! -L "$snapshot" ]]
if [[ -e "$snapshot" ]]; then
  [[ -d "$snapshot" && "$(realpath -e -- "$snapshot")" == "$snapshot" ]]
  [[ "$(stat -c %u -- "$snapshot")" == "$(id -u)" ]]
  rm -r --one-file-system -- "$snapshot"
  [[ ! -e "$snapshot" ]]
fi
echo "Fresh isolated Git history cleaned"
echo "Fresh protected launcher roots cleaned"
