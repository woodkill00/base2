"""Add hosted-only constraints to the locally verified supported recipe."""
from pathlib import Path
import hashlib
import json
import re
import runpy
import sys

runpy.run_path(str(Path(__file__).with_name("historical.py")))
f = Path("Dockerfile.candidate")
text = f.read_text()

def patch(old, new):
    global text
    if text.count(old) != 1:
        raise ValueError(f"expected one occurrence of {old!r}")
    text = text.replace(old, new)

def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()

bs = " " + chr(92) + "\n"
patch("alpine:3.20.3@sha256:029a752048e32e843bd6defe3841186fb8d19a28dae8ec287f433bb9d6d1ad85",
      "alpine:3.24.4@sha256:0f49f331d9212aff11b932863be4eb01cdf962969aa86dab7d1ee21ac6f5f52b")
rustflags = '  RUSTFLAGS="-C target-feature=+crt-static"'
patch(rustflags + bs + '  test -s Cargo.lock && cargo cinstall --locked --release',
      bs.join(('  test -s Cargo.lock &&', rustflags, '  cargo cinstall --locked --release')))
if digest(text) != "ee4cad4a90f442e927abb6270519a22ad57015d7a81f0a7c3ffe7f75d7fac411":
    sys.exit("Supported candidate did not match reviewed recipe SHA-256")

Path("Dockerfile.supported").write_text(text)

patch(rustflags + bs + '  cargo cinstall --locked --release', bs.join((
    '  python3 /base2-check-cargo-lock.py Cargo.lock &&',
    '  cp Cargo.lock /tmp/rav1e.lock &&',
    '  cargo fetch --locked &&',
    rustflags,
    '  cargo cinstall --frozen --release --library-type staticlib &&',
    '  cmp Cargo.lock /tmp/rav1e.lock'
)))
rsvg_start = text.index('ARG LIBRSVG_VERSION=2.60.0')
rsvg_end = text.index('\n\n', text.index('ninja -j$(nproc) -vC build install', rsvg_start))
text = text[:rsvg_start] + "ARG LIBRSVG_VERSION=2.62.2\nARG LIBRSVG_URL=\"https://download.gnome.org/sources/librsvg/2.62/librsvg-$LIBRSVG_VERSION.tar.xz\"\nARG LIBRSVG_SHA256=c0c1367e381e1ae4842a78f1b57c656ff19b25637e3a6527cb44ae5a1cc68d65\nRUN echo BASE2_RAV1E_PHASE librsvg started && \\\n  wget $WGET_OPTS -O librsvg.tar.xz \"$LIBRSVG_URL\" && \\\n  echo \"$LIBRSVG_SHA256  librsvg.tar.xz\" | sha256sum --status -c - && \\\n  tar $TAR_OPTS librsvg.tar.xz && cd librsvg-* && \\\n  python3 /base2-check-cargo-lock.py Cargo.lock && \\\n  cp Cargo.lock /tmp/librsvg.lock && \\\n  cargo fetch --locked && \\\n  test \"$(rustc -vV | sed -n 's/^host: //p')\" = x86_64-alpine-linux-musl && \\\n  test \"$(grep -Fc \"rustc_cmd.extend(['--crate-type', 'staticlib'])\" meson/query-rustc.py)\" = 1 && \\\n  sed -i \"/rustc_cmd.extend(\\\\['--crate-type', 'staticlib'\\\\])/s/'staticlib'/'staticlib', '-C', 'target-feature=+crt-static'/\" meson/query-rustc.py && \\\n  test \"$(grep -Fc \"'-C', 'target-feature=+crt-static'\" meson/query-rustc.py)\" = 1 && \\\n  native_libs=\"$(python3 meson/query-rustc.py \"$(command -v rustc)\" --target x86_64-alpine-linux-musl --query=native-static-libs)\" && \\\n  printf '%s\\n' \"$native_libs\" | grep -Eq '(^| )gcc_eh( |$)' && \\\n  ! printf '%s\\n' \"$native_libs\" | grep -Eq '(^| )gcc_s( |$)' && \\\n  test -f \"$(cc -print-file-name=libgcc_eh.a)\" && \\\n  export CARGO_TARGET_X86_64_ALPINE_LINUX_MUSL_RUSTFLAGS=\"-C target-feature=+crt-static\" && \\\n  export CARGO_NET_OFFLINE=true && \\\n  meson setup build \\\n    -Dbuildtype=release \\\n    -Ddefault_library=static \\\n    -Dtriplet=x86_64-alpine-linux-musl \\\n    -Ddocs=disabled \\\n    -Dintrospection=disabled \\\n    -Dpixbuf=disabled \\\n    -Drsvg-convert=disabled \\\n    -Dpixbuf-loader=disabled \\\n    -Dvala=disabled \\\n    -Dtests=false && \\\n  ninja -j4 -vC build install && cmp Cargo.lock /tmp/librsvg.lock && \\\n  echo BASE2_RAV1E_PHASE librsvg complete" + text[rsvg_end:]
# Apply a supplier-proven change only to static GModule metadata.
position = text.index('# bump: harfbuzz')
text = text[:position] + "# Apply the supplier's static PIE TLS fix to only the static GModule metadata.\n# Source: wader/static-ffmpeg 4b17d862fa55c87ab67956dd043dae72038ec259.\nRUN for p in /usr/local/lib/pkgconfig/gmodule-2.0.pc /usr/local/lib/pkgconfig/gmodule-export-2.0.pc; do \\\n      test -f \"$p\" && grep -Fq -- '-Wl,--export-dynamic' \"$p\" && \\\n      sed -i 's/-Wl,--export-dynamic//g' \"$p\" && \\\n      ! grep -Fq -- '-Wl,--export-dynamic' \"$p\" || exit 1; \\\n    done && \\\n    echo BASE2_SVG_TOOLCHAIN gmodule_static_export_removed\n\n" + text[position:]
patch('# before aom as libvmaf uses it', 'COPY check-cargo-lock.py /base2-check-cargo-lock.py\n# before aom as libvmaf uses it')
# Use TLS for the supplier that still publishes an HTTP recipe URL;
# all release tarballs still must match their original, exact SHA-256.
patch('http://downloads.xiph.org/releases/theora/', 'https://downloads.xiph.org/releases/theora/')
for var, archive in {
    "LIBGME_COMMIT": "a6387d938c9966baf85610929dcc7ecda5f0178e38caefde1bdd877b09e1e3ad",
    "LIBGSM_COMMIT": "84458d2937acff8860c30c7582325d97c26ddd586b6524cb39ff55583a42aaea",
    "LIBUDFREAD_COMMIT": "96cc38d9c825ac7b27cdc9a1b57ed4bc034da1575426d704607347f6f922654f",
    "UAVS3D_COMMIT": "4253642b4c57ceac93293840a09dbbf02c2e54996e2c40238aa8a727f48784ba",
    "X264_VERSION": "e92edc35efe3f8c3effb0c04854de0f8428cc09a218b2062ec3fe44f8ad2aa4e",
}.items():
    old = f"git checkout --recurse-submodules ${var}"
    check = f'test "$(git archive --format=tar HEAD | sha256sum | cut -d " " -f1)" = {archive}'
    patch(old, f'git checkout --detach "${var}" && {check}')
aom_check = 'RUN cd aom && test $(git rev-parse HEAD) = $AOM_COMMIT'
patch(aom_check, aom_check + ' && test "$(git archive --format=tar HEAD | sha256sum | cut -d " " -f1)" = '
      '476a8ec991ae9fc73edb22722c25e3c45c255eee59a4b642d4a019f8fd7a0858')
shine = '  tar $TAR_OPTS libshine.tar.gz && cd shine* &&'
patch(shine + bs, bs.join((shine, "  python3 -c 'from pathlib import Path; p=Path(\"src/lib/l3mdct.h\"); old=b\"void shine_mdct_initialise();\\r\\n\"; new=b\"void shine_mdct_initialise(shine_global_config *config);\\r\\n\"; s=p.read_bytes(); assert s.count(old)==1 and b\"void shine_mdct_initialise(shine_global_config *config)\" in p.with_suffix(\".c\").read_bytes(); p.write_bytes(s.replace(old,new))' &&", '')))
uavs_marker = '  mkdir build/linux && cd build/linux &&'
patch(uavs_marker + bs + '  cmake' + bs,
      bs.join((uavs_marker, '  cmake', '    -DCMAKE_POLICY_VERSION_MINIMUM=3.5', '')))
# Keep the signed source pin and apply only the privately typed xavs2 shim.
xavs2_root = '  tar $TAR_OPTS xavs2.tar.gz && cd xavs2-*/build/linux &&'
patch(xavs2_root + bs,
      bs.join((xavs2_root, '  python3 /base2-patch-xavs2.py &&', '')))
xavs2_run = '# TODO: seems to be issues with asm on musl\nRUN' + bs + '  wget $WGET_OPTS -O xavs2.tar.gz'
patch(xavs2_run, 'COPY patch-xavs2.py /base2-patch-xavs2.py\n' + xavs2_run)
# Xvid 1.3.7 uses bool as an identifier; keep pre-C23 GNU C only here.
patch('CFLAGS="$CFLAGS -fstrength-reduce -ffast-math" ./configure',
      'CFLAGS="$CFLAGS -fstrength-reduce -ffast-math -std=gnu17" ./configure')
# Alpine splits static FFTW out of fftw-dev. Rubber Band's static .pc
# requires fftw3 explicitly; use the signature-verified matching package.
patch('  fftw-dev' + bs, '  fftw-dev=3.3.11-r0 fftw-static=3.3.11-r0' + bs)
# Distinguish FFmpeg configure's own fatal predicate from benign config.log probes.
configure_tee = '  || (cat ffbuild/config.log ; false)' + bs + '  && make -j$(nproc) install'
patch(configure_tee, bs.join((
    '  > /tmp/base2-ffmpeg-configure.out 2>&1',
    '  || (cat ffbuild/config.log > /tmp/base2-ffmpeg-configure.private 2>/dev/null; '
    'python3 /base2-project-ffmpeg-configure.py /tmp/base2-ffmpeg-configure.out; false)',
    '  && echo BASE2_FFMPEG_CONFIGURE_OK && make -j$(nproc) install'
)))
configure_start = 'ARG FFMPEG_VERSION=9.0.3'
patch(configure_start, 'COPY project_configure_failure.py /base2-project-ffmpeg-configure.py\n' + configure_start)
# Limit process fan-out for upstream commands that use nproc.
text = text.replace('$(nproc)', '4').replace('cmake --build build/release-static -j &&', 'cmake --build build/release-static -j4 &&')
patch('ENTRYPOINT ["/ffmpeg"]', '''ENTRYPOINT ["/ffmpeg"]

# Local export for runtime checks in this same ephemeral runner. No registry output.
FROM scratch AS parity-export
COPY --from=builder /usr/local/bin/ffmpeg /usr/local/bin/ffprobe /versions.json /
''')
f.write_text(text)
archive_pins = dict(re.findall(r"^ARG ([A-Z0-9_]+)_SHA256=([0-9a-f]{64})$", text, re.M))
if len(archive_pins) != 46:
    sys.exit(f"expected 46 release archive hashes, got {len(archive_pins)}")
git_pins = dict(re.findall(r"^ARG ([A-Z0-9_]+)=(?:\")?([0-9a-f]{40})(?:\")?$", text, re.M))
if len(git_pins) != 7:
    sys.exit(f"expected 7 git pins, got {len(git_pins)}")
print(json.dumps({"recipe_sha256": digest(text), "archive_sha256": archive_pins,
                  "source_commits": git_pins}, indent=2, sort_keys=True))
