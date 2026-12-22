#!/bin/sh
# Private, NUL-framed inventory. Pipe directly into the allowlisted checker.
set -eu
cd -- "$1"
for f in ./* ./.[!.]* ./..?*; do
  if [ -L "$f" ]; then
    kind=n
  elif [ -f "$f" ]; then
    kind=f
  elif [ -e "$f" ]; then
    kind=n
  else
    continue
  fi
  printf '%s%s\000' "$kind" "${f#./}"
done
