#!/bin/sh
set -eu
phase() { printf 'BASE2_RAV1E_PHASE %s %s\n' "$1" "$2"; }
get() { curl --proto '=https' --proto-redir '=https' --max-time 90 --retry 1 -fsSL "$1" -o "$2"; }
phase source started
get https://ffmpeg.org/releases/ffmpeg-9.0.3.tar.xz ffmpeg.tar.xz
get https://ffmpeg.org/releases/ffmpeg-9.0.3.tar.xz.asc ffmpeg.tar.xz.asc
get https://ffmpeg.org/ffmpeg-devel.asc ffmpeg-key.asc
printf '%s  %s\n' ca9648b3add91f598ae8fecdddc18d8e58adc210efff22fd14a3ed39664aa7da ffmpeg.tar.xz | sha256sum -c -
export GNUPGHOME=/tmp/probe-gpg
mkdir -m 700 "$GNUPGHOME"
gpg --batch --dearmor --output /tmp/ffmpeg-keys.gpg ffmpeg-key.asc
gpg --batch --no-default-keyring --keyring /tmp/ffmpeg-keys.gpg --status-fd 1 --verify ffmpeg.tar.xz.asc ffmpeg.tar.xz > /tmp/ffmpeg-verify
awk '$2=="VALIDSIG" && ($3=="FCF986EA15E6E293A5644F10B4322F04D67658D8" || $12=="FCF986EA15E6E293A5644F10B4322F04D67658D8"){ok++} $2 ~ /^(BADSIG|EXPSIG|EXPKEYSIG|REVKEYSIG|ERRSIG|KEYREVOKED)$/ { bad++ } END { exit !(ok==1&&!bad) }' /tmp/ffmpeg-verify
get https://github.com/xiph/rav1e/archive/v0.7.1.tar.gz rav1e.tar.gz
printf '%s  %s\n' da7ae0df2b608e539de5d443c096e109442cdfa6c5e9b4014361211cf61d030c rav1e.tar.gz | sha256sum -c -
phase source complete
phase cargo started
tar -xf rav1e.tar.gz
(
 cd rav1e-0.7.1
 python3 /work/check-cargo-lock.py Cargo.lock
 cp Cargo.lock /tmp/rav1e.lock
 cargo fetch --locked
 case "$CRT_FEATURE" in +crt-static|-crt-static) ;; *) exit 2;; esac
 RUSTFLAGS="-C target-feature=$CRT_FEATURE" cargo cinstall --frozen --release --library-type staticlib
 cmp Cargo.lock /tmp/rav1e.lock
)
phase cargo complete
phase configure started
tar -xf ffmpeg.tar.xz
cd ffmpeg-9.0.3
test "$(grep -Fc 'add_ldexeflags -fPIE -pie' configure)" = 2
sed -i 's/add_ldexeflags -fPIE -pie/add_ldexeflags -fPIE -static-pie/' configure
./configure --pkg-config-flags=--static --extra-cflags=-fopenmp \
 --extra-ldflags="-fopenmp -Wl,--allow-multiple-definition -Wl,-z,stack-size=2097152" \
 --toolchain=hardened --disable-debug --disable-shared --enable-static \
 --disable-doc --disable-autodetect --disable-network --disable-everything \
 --disable-ffplay --enable-librav1e --enable-encoder=librav1e \
 --enable-indev=lavfi --enable-decoder=wrapped_avframe --enable-muxer=ivf \
 --enable-filter=testsrc2,format,null --enable-protocol=file
phase configure complete
phase ffmpeg started
make -j4 ffmpeg ffprobe
readelf -Wl ./ffmpeg | grep -Eq '^ *GNU_STACK .* 0x200000 RW '
! readelf -Wl ./ffmpeg | grep -Eq '^ *INTERP'
! readelf -Wd ./ffmpeg | grep -Eq '\((NEEDED|RPATH|RUNPATH)\)'
phase ffmpeg complete
python3 - "$CRT_FEATURE" <<'PY'
import json,subprocess,sys
from pathlib import Path
feature=sys.argv[1]
encode=['./ffmpeg','-nostdin','-v','error','-y','-filter_threads','1','-f','lavfi','-i','testsrc2=size=64x64:rate=4','-frames:v','4','-pix_fmt','yuv420p','-threads','2','-c:v','librav1e','-speed','10','-f','ivf','/tmp/rav1e.ivf']
print('BASE2_RAV1E_PHASE encode started',flush=True)
try:
 result=subprocess.run(encode,timeout=35,capture_output=True)
 verdict={'exitCode':result.returncode,'stderrBytes':len(result.stderr),
          'phase':'encode','diagnostic':'signal_segv' if result.returncode==-11 else 'nonzero_exit' if result.returncode else 'none'}
except subprocess.TimeoutExpired:
 verdict={'exitCode':None,'stderrBytes':0,'phase':'encode','diagnostic':'timeout'}
verdict.update(feature=feature,sourceVersion='9.0.3',rav1eVersion='0.7.1',ivfBytes=Path('/tmp/rav1e.ivf').stat().st_size if Path('/tmp/rav1e.ivf').exists() else 0)
# Export only bounded evidence, never the executable or file content.
Path('/work/result.json').write_text(json.dumps(verdict,sort_keys=True)+'\n')
print('BASE2_RAV1E_PHASE encode complete',flush=True)
PY
