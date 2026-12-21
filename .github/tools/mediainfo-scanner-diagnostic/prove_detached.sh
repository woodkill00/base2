#!/bin/sh
set -eu
export LC_ALL=C TZ=UTC
cd /var/lib/clamav
test "$(command -v sigtool)" = /usr/bin/sigtool
test -f /usr/bin/sigtool && test ! -L /usr/bin/sigtool && test -x /usr/bin/sigtool
test "$#" -eq 2
case "$1:$2" in *[!0-9:]*|:*|*:) exit 2;; esac
identity=$(/usr/bin/clamscan --database=/var/lib/clamav --version)
case "$identity" in "ClamAV 1.5.4/$1/"*) ;; *) exit 1;; esac
epoch="$(date -u -D '%a %b %e %H:%M:%S %Y' -d "${identity#*/*/}" +%s)"
test "$epoch" = "$2"
age=$(( $(date -u +%s) - epoch ))
test "$age" -ge -300 && test "$age" -le 86400
main=0; daily=0; bytecode=0
while IFS=' ' read -r digest file extra; do
  test -z "$extra" && test "${#digest}" -eq 64
  case "$digest" in *[!0-9a-f]*) exit 1;; esac
  case "$file" in
    main.cvd) test "$main" = 0; main=1;;
    daily.cvd) test "$daily" = 0; daily=1;;
    bytecode.cvd) test "$bytecode" = 0; bytecode=1;;
    *) exit 1;;
  esac
  test -f "$file" && test ! -L "$file" && test "$(stat -c %s "$file")" -le 134217728
  test "$(sha256sum "$file")" = "$digest  $file"
  ver="$(head -c 512 "$file" | cut -d: -f3)"
  case "$ver" in ''|*[!0-9]*) exit 1;; esac
  test "${#ver}" -le 12
  side="${file%.cvd}-$ver.cvd.sign"
  test -f "$side" && test ! -L "$side" && test "$(stat -c %s "$side")" -le 65536
  answer=$(/usr/bin/sigtool --fips-limits --cvdcertsdir=/etc/clamav/certs --info "$file")
  test "$(printf '%s\n' "$answer" | grep -Fxc 'Verification OK.')" = 1
  sha256sum "$side"
done
test "$main$daily$bytecode" = 111
