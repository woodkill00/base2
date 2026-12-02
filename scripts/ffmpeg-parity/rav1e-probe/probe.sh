#!/bin/sh
set -eu
ulimit -c 0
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
phase source complete
if [ "$LINK_MODE" = svg-and-av1 ]; then
  get https://github.com/xiph/rav1e/archive/v0.7.1.tar.gz rav1e.tar.gz
  printf '%s  %s\n' da7ae0df2b608e539de5d443c096e109442cdfa6c5e9b4014361211cf61d030c rav1e.tar.gz | sha256sum -c -
  phase cargo started
  tar -xf rav1e.tar.gz
  (
   cd rav1e-0.7.1
   python3 /work/check-cargo-lock.py Cargo.lock
   cp Cargo.lock /tmp/rav1e.lock
   cargo fetch --locked
   RUSTFLAGS="-C target-feature=+crt-static" cargo cinstall --frozen --release --library-type staticlib
   cmp Cargo.lock /tmp/rav1e.lock
  )
  phase cargo complete
fi
phase native started
pc_exists=0
pc_static=0
pkg-config --exists librsvg-2.0 || pc_exists=$?
pkg-config --static --cflags --libs librsvg-2.0 cairo > /tmp/svg-pc-flags.private 2> /tmp/svg-pc.private || pc_static=$?
printf 'BASE2_SVG_PREFLIGHT pc_exists %s\nBASE2_SVG_PREFLIGHT pc_static %s\n' "$pc_exists" "$pc_static"
native_status=0
cc -O2 -fPIE -fstack-protector-all -static-pie -Wl,-z,now,-z,relro,-z,stack-size=2097152 \
 /work/svg-smoke.c -o /tmp/native-svg $(cat /tmp/svg-pc-flags.private) \
 > /tmp/native-svg-compile.private 2>&1 || native_status=$?
export native_status
printf 'BASE2_SVG_PREFLIGHT native_compile %s\n' "$native_status"
printf '%s\n' '<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32"><rect width="32" height="32" fill="blue"/></svg>' > /tmp/native-preflight.svg
if [ "$native_status" -eq 0 ]; then
  xml_wrap_status=0
  cc -D BASE2_XML_BOUNDARY -O2 -fPIE -fstack-protector-all -static-pie -Wl,-z,now,-z,relro,-z,stack-size=2097152 \
    -Wl,--wrap=xmlInitParser,--wrap=xmlCreateIOParserCtxt,--wrap=xmlParseDocument \
    $(pkg-config --cflags libxml-2.0) /work/svg-smoke.c -o /tmp/native-svg-xml \
    $(cat /tmp/svg-pc-flags.private) > /tmp/native-svg-xml-compile.private 2>&1 || xml_wrap_status=$?
  printf 'BASE2_SVG_PREFLIGHT xml_wrap_compile %s\n' "$xml_wrap_status"
  if [ "$xml_wrap_status" -eq 0 ]; then
    xml_run=0
    timeout 30s /tmp/native-svg-xml /tmp/native-preflight.svg > /tmp/native-svg-xml-out.private 2> /tmp/native-svg-xml-err.private || xml_run=$?
    printf 'BASE2_SVG_PREFLIGHT xml_wrap_run %s\n' "$xml_run"
    grep -hEx 'BASE2_SVG_NATIVE_STAGE xml_(init|context|parse)_(started|finished)' /tmp/native-svg-xml-out.private || :
  fi
  for control in gio-only rsvg-type-only rsvg-empty-only; do
    control_status=0
    timeout 30s /tmp/native-svg "--$control" > "/tmp/native-$control-out.private" 2> "/tmp/native-$control-err.private" || control_status=$?
    printf 'BASE2_SVG_CONTROL %s %s\n' "$control" "$control_status"
  done
  cairo_status=0
  timeout 30s /tmp/native-svg --cairo-only > /tmp/native-cairo-out.private 2> /tmp/native-cairo-err.private || cairo_status=$?
  printf 'BASE2_SVG_PREFLIGHT cairo_only_run %s\n' "$cairo_status"
  smoke_status=0
  timeout 30s /tmp/native-svg /tmp/native-preflight.svg > /tmp/native-svg-out.private 2> /tmp/native-svg-run.private || smoke_status=$?
  printf 'BASE2_SVG_PREFLIGHT native_run %s\n' "$smoke_status"
  grep -hEx 'BASE2_SVG_NATIVE_STAGE (gio_create|gio_read|rsvg_type|rsvg_empty|rsvg_empty_cleanup|cairo_only|svg_open|cairo_create|svg_render|pixel_check|cleanup)_(started|finished)' \
    /tmp/native-gio-only-out.private /tmp/native-rsvg-type-only-out.private /tmp/native-rsvg-empty-only-out.private \
    /tmp/native-cairo-out.private /tmp/native-svg-out.private || :
fi
report_links() {
  python3 - "$@" <<'PY'
from pathlib import Path
import re,sys
approved={"gcc_s","gcc_eh","gcc","unwind","xml2","gobject-2.0","gmodule-2.0","cairo","z","intl","iconv","gomp","dav1d","ffi","stdc++","librsvg-2.0"}
scope=sys.argv[1]
assert scope in {"configuration","native","pkgconfig"}
reports=set()
for f in sys.argv[2:]:
 p=Path(f)
 if not p.is_file():
  continue
 with p.open("rb") as inner:
  inner.seek(max(0,p.stat().st_size-200000))
  text=inner.read(200000).decode("utf-8","replace")
 if p.name=="config.log":
  markers=list(re.finditer(r"(?mi)^(?:require_pkg_config|check_pkg_config|test_pkg_config) +(?:librsvg|librsvg-2\.0)\b.*$",text))
  if not markers:
   continue
  text=text[markers[-1].start():]
 for l in text.splitlines():
  m=re.search(r"cannot find -l([-+\w.]+)",l)
  n=re.search(r"Package '?([-+\w.]+)'?.*not found",l)
  if m: reports.add(("missing_library", m[1] if m[1] in approved else "other"))
  elif n: reports.add(("missing_package", n[1] if n[1] in approved else "other"))
  elif "multiple definition of" in l: reports.add(("duplicate_symbol","other"))
  elif "undefined reference to" in l: reports.add(("undefined_reference","other"))
  elif "fatal error:" in l and "No such file" in l: reports.add(("header_error","other"))
for summary in sorted(reports)[:14] or [("unclassified","other")]:
 print("BASE2_SVG_LINK_DETAIL",scope,*summary)
PY
}
if [ "$pc_static" -ne 0 ]; then report_links pkgconfig /tmp/svg-pc.private; fi
if [ "$native_status" -ne 0 ]; then report_links native /tmp/native-svg-compile.private; fi
phase native complete
phase configure started
tar -xf ffmpeg.tar.xz
cd ffmpeg-9.0.3
test "$(grep -Fc 'add_ldexeflags -fPIE -pie' configure)" = 2
sed -i 's/add_ldexeflags -fPIE -pie/add_ldexeflags -fPIE -static-pie/' configure
set -- --enable-librsvg --enable-decoder=librsvg --enable-demuxer=image2 --enable-encoder=rawvideo --enable-muxer=rawvideo
if [ "$LINK_MODE" = svg-and-av1 ]; then set -- "$@" --enable-librav1e --enable-encoder=librav1e; fi
./configure --pkg-config-flags=--static --extra-cflags=-fopenmp \
 --extra-ldflags="-fopenmp -Wl,--allow-multiple-definition -Wl,-z,stack-size=2097152" \
 --toolchain=hardened --disable-debug --disable-shared --enable-static \
 --disable-doc --disable-autodetect --disable-network --disable-everything \
 --disable-ffplay \
 --enable-indev=lavfi --enable-decoder=wrapped_avframe --enable-muxer=ivf \
 --enable-filter=testsrc2,format,null --enable-protocol=file "$@" > /tmp/base2-probe-configure.txt 2>&1 || {
  report_links configuration /tmp/base2-probe-configure.txt ffbuild/config.log
  if grep -Fq 'ERROR: librsvg-2.0 not found using pkg-config' /tmp/base2-probe-configure.txt; then
    echo BASE2_RAV1E_CONFIGURE_DIAGNOSTIC librsvg_pkg_config
  elif grep -Fq 'ERROR: rav1e' /tmp/base2-probe-configure.txt; then
    echo BASE2_RAV1E_CONFIGURE_DIAGNOSTIC rav1e_pkg_config
  else
    echo BASE2_RAV1E_CONFIGURE_DIAGNOSTIC unclassified
  fi
  exit 1
}
phase configure complete
phase ffmpeg started
make -j4 ffmpeg ffprobe
readelf -Wl ./ffmpeg | grep -Eq '^ *GNU_STACK .* 0x200000 RW '
! readelf -Wl ./ffmpeg | grep -Eq '^ *INTERP'
! readelf -Wd ./ffmpeg | grep -Eq '\((NEEDED|RPATH|RUNPATH)\)'
phase ffmpeg complete
python3 - "$LINK_MODE" <<'PY'
import json,os,re,subprocess,sys
from pathlib import Path
phase = lambda name, state: print("BASE2_RAV1E_PHASE", name, state, flush=True)
source=Path('/tmp/tile.svg')
source.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32"><rect width="32" height="32" fill="blue"/></svg>')
target=Path('/tmp/tile.bgra')
mode=sys.argv[1]
buckets={
 'thread_runtime':r'\b(?:pthread_create|__pthread_create|start_thread|__clone)\b',
 'allocation':r'\b(?:calloc|malloc|realloc|free|__rust_alloc)\b',
 'cairo':r'\b_*cairo[_a-z0-9]+',
 'svg':r'\b(?:rsvg_handle_|librsvg|rsvg::)',
 'glib':r'\b(?:g_object_|glib::|g_type_)',
}
def attempt(args):
 try:
  r=subprocess.run(args,timeout=25,capture_output=True)
  return r.returncode,len(r.stderr),r.stdout.startswith(b'ffmpeg version 9.0.3')
 except subprocess.TimeoutExpired:
  return None,0,False
def classify(args, code):
 if code!=-11: return "not_needed"
 try:
  gdb=['gdb','-nx','-batch','-iex','set auto-load off','-iex','set debuginfod enabled off',
       '-ex','set disable-randomization off','-ex','run','-ex','bt 8','--args',*args]
  result=subprocess.run(gdb,timeout=20,capture_output=True,env={'PATH':'/usr/bin:/bin','LC_ALL':'C','HOME':'/tmp'})
 except subprocess.TimeoutExpired:
  return 'debugger_timeout'
 msg=(result.stdout+result.stderr).decode('utf-8','replace')
 frames=[line for line in msg.splitlines() if re.match(r'^#[0-7] ',line)]
 if not frames:
  return 'debugger_restricted' if 'Operation not permitted' in msg else 'no_backtrace'
 for frame in frames:
  for key,pattern in buckets.items():
   if re.search(pattern,frame): return key
 return 'other_symbol_or_unknown'
phase("svg", "started")
version,_,banner=attempt(['./ffmpeg','-version'])
decode=['./ffmpeg','-nostdin','-v','error','-y','-f','image2','-c:v','librsvg','-i',str(source),'-frames:v','1','-c:v','rawvideo','-f','rawvideo',str(target)]
scode,serr,_=attempt(decode)
cc=int(os.environ['native_status'])
native=['/tmp/native-svg',str(source)]
ncode,nerr,_=attempt(native) if cc==0 else (None,0,False)
verdict=dict(
 svgExitCode=scode,svgStderrBytes=serr,svgBytes=target.stat().st_size if target.exists() else 0,
 nativeCompileExitCode=cc,nativeExitCode=ncode,nativeStderrBytes=nerr,
 svgStack=classify(decode,scode),nativeStack=classify(native,ncode),
 versionExitCode=version,versionBanner=banner,mode=mode,sourceVersion='9.0.3',libVersion='2.62.2',
)
phase("svg","complete")
verdict.update(av1ExitCode=None,av1StderrBytes=0,av1Bytes=0)
if mode=='svg-and-av1':
 phase("av1","started")
 av1=Path('/tmp/rav1e.ivf')
 command=['./ffmpeg','-nostdin','-v','error','-y','-filter_threads','1','-f','lavfi','-i','testsrc2=size=64x64:rate=4','-frames:v','4','-pix_fmt','yuv420p','-threads','2','-c:v','librav1e','-speed','10','-f','ivf',str(av1)]
 acode,aerr,_=attempt(command)
 verdict.update(av1ExitCode=acode,av1StderrBytes=aerr,av1Bytes=av1.stat().st_size if av1.exists() else 0)
 phase("av1","complete")
Path('/work/result.json').write_text(json.dumps(verdict,sort_keys=True)+'\n')
PY
