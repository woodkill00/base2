#!/bin/sh
# Use the reviewed native compiler driver; only final media executables get maps.
set -eu
case ${0##*/} in
    *-cxx) driver=/usr/bin/g++ ;;
    *) driver=/usr/bin/gcc ;;
esac
out=''
next=0
for arg in "$@"; do
    if [ "$next" -eq 1 ]; then
        [ -z "$out" ] || exit 2
        out=$arg
        next=0
    elif [ "$arg" = "-o" ]; then
        next=1
    fi
done
[ "$next" -eq 0 ] || exit 2
label=${out##*/}
case "$label" in
    ffmpeg|ffprobe|ffmpeg_g|ffprobe_g)
        dir=/tmp/base2-final-link-maps
        umask 077
        mkdir -p "$dir"
        token="$dir/$label"
        test ! -e "$token.map"
        printf '%s\n' "$PWD" > "$token.cwd"
        exec "$driver" "$@" "-Wl,-Map,$token.map"
        ;;
    *) exec "$driver" "$@" ;;
esac
