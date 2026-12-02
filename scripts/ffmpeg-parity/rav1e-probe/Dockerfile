FROM --platform=linux/amd64 alpine:3.24.4@sha256:0f49f331d9212aff11b932863be4eb01cdf962969aa86dab7d1ee21ac6f5f52b AS probe
RUN echo BASE2_RAV1E_PHASE packages started && apk add --no-cache \
  coreutils \
  pkgconfig \
  wget \
  rust cargo cargo-c \
  openssl-dev openssl-libs-static \
  ca-certificates \
  bash \
  tar \
  build-base \
  autoconf automake \
  libtool \
  diffutils \
  cmake meson ninja \
  git \
  yasm nasm \
  texinfo \
  jq \
  zlib-dev zlib-static \
  bzip2-dev bzip2-static \
  libxml2-dev libxml2-static \
  expat-dev expat-static \
  fontconfig-dev fontconfig-static \
  freetype freetype-dev freetype-static \
  graphite2-static \
  tiff tiff-dev \
  libjpeg-turbo libjpeg-turbo-dev \
  libpng-dev libpng-static \
  giflib giflib-dev \
  fribidi-dev fribidi-static \
  brotli-dev brotli-static \
  soxr-dev soxr-static \
  tcl \
  numactl-dev \
  cunit cunit-dev \
  fftw-dev=3.3.11-r0 fftw-static=3.3.11-r0 \
  libsamplerate-dev libsamplerate-static \
  vo-amrwbenc-dev vo-amrwbenc-static \
  snappy snappy-dev snappy-static \
  xxd \
  xz-dev xz-static \
  python3 py3-packaging \
  linux-headers \
  curl \
  libdrm-dev gnupg gdb && echo BASE2_RAV1E_PHASE packages complete

ARG CFLAGS="-O3 -static-libgcc -fno-strict-overflow -fstack-protector-all -fPIC"
ARG CXXFLAGS="-O3 -static-libgcc -fno-strict-overflow -fstack-protector-all -fPIC"
ARG LDFLAGS="-Wl,-z,relro,-z,now"
ARG WGET_OPTS="--retry-on-host-error --retry-on-http-error=429,500,502,503"
ARG TAR_OPTS="--no-same-owner --extract --file"
WORKDIR /work
COPY check-cargo-lock.py /work/check-cargo-lock.py
ARG LINK_MODE=svg-only
RUN case "$LINK_MODE" in svg-only|svg-and-av1) ;; *) exit 2;; esac
# own build as alpine glib links with libmount etc
# bump: glib /GLIB_VERSION=([\d.]+)/ https://gitlab.gnome.org/GNOME/glib.git|^2
# bump: glib after ./hashupdate Dockerfile GLIB $LATEST
# bump: glib link "NEWS" https://gitlab.gnome.org/GNOME/glib/-/blob/main/NEWS?ref_type=heads
ARG GLIB_VERSION=2.84.1
ARG GLIB_URL="https://download.gnome.org/sources/glib/2.84/glib-$GLIB_VERSION.tar.xz"
ARG GLIB_SHA256=2b4bc2ec49611a5fc35f86aca855f2ed0196e69e53092bab6bb73396bf30789a
RUN echo BASE2_RAV1E_PHASE glib started && \
  run_glib() { \
    stage="$1"; shift; rc=0; \
    printf 'BASE2_GLIB_STEP %s started 0\n' "$stage"; \
    "$@" || rc=$?; \
    printf 'BASE2_GLIB_STEP %s exited %s\n' "$stage" "$rc"; \
    if [ "$rc" -ne 0 ]; then exit "$rc"; fi; \
  }; \
  verify_glib() { printf '%s  %s\n' "$GLIB_SHA256" glib.tar.xz | sha256sum --status -c -; }; \
  run_glib download wget $WGET_OPTS -O glib.tar.xz "$GLIB_URL" && \
  run_glib checksum verify_glib && \
  run_glib extract tar $TAR_OPTS glib.tar.xz && \
  run_glib enter cd glib-* && \
  run_glib configure meson setup build \
    -Dbuildtype=release \
    -Ddefault_library=static \
    -Dlibmount=disabled && \
  run_glib compile_install ninja -j4 -vC build install && \
  echo BASE2_RAV1E_PHASE glib complete
# Apply the supplier's static PIE TLS fix to only the static GModule metadata.
# Source: wader/static-ffmpeg 4b17d862fa55c87ab67956dd043dae72038ec259.
RUN for p in /usr/local/lib/pkgconfig/gmodule-2.0.pc /usr/local/lib/pkgconfig/gmodule-export-2.0.pc; do \
      test -f "$p" && grep -Fq -- '-Wl,--export-dynamic' "$p" && \
      sed -i 's/-Wl,--export-dynamic//g' "$p" && \
      ! grep -Fq -- '-Wl,--export-dynamic' "$p" || exit 1; \
    done && \
    echo BASE2_SVG_TOOLCHAIN gmodule_static_export_removed

# bump: harfbuzz /LIBHARFBUZZ_VERSION=([\d.]+)/ https://github.com/harfbuzz/harfbuzz.git|*
# bump: harfbuzz after ./hashupdate Dockerfile LIBHARFBUZZ $LATEST
# bump: harfbuzz link "NEWS" https://github.com/harfbuzz/harfbuzz/blob/main/NEWS
ARG LIBHARFBUZZ_VERSION=14.3.1
ARG LIBHARFBUZZ_URL="https://github.com/harfbuzz/harfbuzz/releases/download/$LIBHARFBUZZ_VERSION/harfbuzz-$LIBHARFBUZZ_VERSION.tar.xz"
ARG LIBHARFBUZZ_SHA256=9dae9538aae2ffdf70cec31f2c27bf68e2aaeeae3112688467697d5faf6194f7
RUN echo BASE2_RAV1E_PHASE harfbuzz started && \
  wget $WGET_OPTS -O harfbuzz.tar.xz "$LIBHARFBUZZ_URL" && \
  echo "$LIBHARFBUZZ_SHA256  harfbuzz.tar.xz" | sha256sum --status -c - && \
  tar $TAR_OPTS harfbuzz.tar.xz && cd harfbuzz-* && \
  meson setup build \
    -Dbuildtype=release \
    -Ddefault_library=static && \
  ninja -j4 -vC build install && \
  echo BASE2_RAV1E_PHASE harfbuzz complete

# bump: cairo /CAIRO_VERSION=([\d.]+)/ https://gitlab.freedesktop.org/cairo/cairo.git|^1
# bump: cairo after ./hashupdate Dockerfile CAIRO $LATEST
# bump: cairo link "NEWS" https://gitlab.freedesktop.org/cairo/cairo/-/blob/master/NEWS?ref_type=heads
ARG CAIRO_VERSION=1.18.4
ARG CAIRO_URL="https://cairographics.org/releases/cairo-$CAIRO_VERSION.tar.xz"
ARG CAIRO_SHA256=445ed8208a6e4823de1226a74ca319d3600e83f6369f99b14265006599c32ccb
RUN echo BASE2_RAV1E_PHASE cairo started && \
  wget $WGET_OPTS -O cairo.tar.xz "$CAIRO_URL" && \
  echo "$CAIRO_SHA256  cairo.tar.xz" | sha256sum --status -c - && \
  tar $TAR_OPTS cairo.tar.xz && cd cairo-* && \
  meson setup build \
    -Dbuildtype=release \
    -Ddefault_library=static \
    -Dtests=disabled \
    -Dquartz=disabled \
    -Dxcb=disabled \
    -Dxlib=disabled \
    -Dxlib-xcb=disabled && \
  ninja -j4 -vC build install && \
  echo BASE2_RAV1E_PHASE cairo complete

# TODO: there is weird "1.90" tag, skip it
# bump: pango /PANGO_VERSION=([\d.]+)/ https://github.com/GNOME/pango.git|/\d+\.\d+\.\d+/|*
# bump: pango after ./hashupdate Dockerfile PANGO $LATEST
# bump: pango link "NEWS" https://gitlab.gnome.org/GNOME/pango/-/blob/main/NEWS?ref_type=heads
ARG PANGO_VERSION=1.56.4
ARG PANGO_URL="https://download.gnome.org/sources/pango/1.56/pango-$PANGO_VERSION.tar.xz"
ARG PANGO_SHA256=17065e2fcc5f5a5bdbffc884c956bfc7c451a96e8c4fb2f8ad837c6413cb5a01
# TODO: add -Dbuild-testsuite=false when in stable release
# TODO: -Ddefault_library=both currently to not fail building tests
RUN echo BASE2_RAV1E_PHASE pango started && \
  wget $WGET_OPTS -O pango.tar.xz "$PANGO_URL" && \
  echo "$PANGO_SHA256  pango.tar.xz" | sha256sum --status -c - && \
  tar $TAR_OPTS pango.tar.xz && cd pango-* && \
  meson setup build \
    -Dbuildtype=release \
    -Ddefault_library=both \
    -Dintrospection=disabled \
    -Dgtk_doc=false && \
  ninja -j4 -vC build install && \
  echo BASE2_RAV1E_PHASE pango complete

# bump: librsvg /LIBRSVG_VERSION=([\d.]+)/ https://gitlab.gnome.org/GNOME/librsvg.git|^2
# bump: librsvg after ./hashupdate Dockerfile LIBRSVG $LATEST
# bump: librsvg link "NEWS" https://gitlab.gnome.org/GNOME/librsvg/-/blob/master/NEWS
ARG LIBRSVG_VERSION=2.62.2
ARG LIBRSVG_URL="https://download.gnome.org/sources/librsvg/2.62/librsvg-$LIBRSVG_VERSION.tar.xz"
ARG LIBRSVG_SHA512=e24bfe516918b329c1dd88b2349a34ef7264aee52a2f1cd28fc22f83b36bd5709bb1841aa308d315d217d77fdd32c18189b901b77f24315ea7f9dfcd40cef0eb
RUN echo BASE2_RAV1E_PHASE librsvg started && \
  wget $WGET_OPTS -O librsvg.tar.xz "$LIBRSVG_URL" && \
  echo "$LIBRSVG_SHA512  librsvg.tar.xz" | sha512sum --status -c - && \
  tar $TAR_OPTS librsvg.tar.xz && cd librsvg-* && \
  python3 /work/check-cargo-lock.py Cargo.lock && \
  cp Cargo.lock /tmp/librsvg.lock && \
  cargo fetch --locked && \
  test "$(rustc -vV | sed -n 's/^host: //p')" = x86_64-alpine-linux-musl && \
  test "$(grep -Fc "rustc_cmd.extend(['--crate-type', 'staticlib'])" meson/query-rustc.py)" = 1 && \
  sed -i "/rustc_cmd.extend(\\['--crate-type', 'staticlib'\\])/s/'staticlib'/'staticlib', '-C', 'target-feature=+crt-static'/" meson/query-rustc.py && \
  test "$(grep -Fc "'-C', 'target-feature=+crt-static'" meson/query-rustc.py)" = 1 && \
  native_libs="$(python3 meson/query-rustc.py "$(command -v rustc)" --target x86_64-alpine-linux-musl --query=native-static-libs)" && \
  printf '%s\n' "$native_libs" | grep -Eq '(^| )gcc_eh( |$)' && \
  ! printf '%s\n' "$native_libs" | grep -Eq '(^| )gcc_s( |$)' && \
  test -f "$(cc -print-file-name=libgcc_eh.a)" && \
  export CARGO_TARGET_X86_64_ALPINE_LINUX_MUSL_RUSTFLAGS="-C target-feature=+crt-static" && \
  export CARGO_NET_OFFLINE=true && \
  meson setup build \
    -Dbuildtype=release \
    -Ddefault_library=static \
    -Dtriplet=x86_64-alpine-linux-musl \
    -Ddocs=disabled \
    -Dintrospection=disabled \
    -Dpixbuf=disabled \
    -Drsvg-convert=disabled \
    -Dpixbuf-loader=disabled \
    -Dvala=disabled \
    -Dtests=false && \
  ninja -j4 -vC build install && cmp Cargo.lock /tmp/librsvg.lock && \
  echo BASE2_RAV1E_PHASE librsvg complete

COPY probe.sh svg-smoke.c /work/
RUN sh /work/probe.sh
FROM scratch
COPY --from=probe /work/result.json /
