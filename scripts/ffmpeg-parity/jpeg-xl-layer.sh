#!/usr/bin/env bash
set -euo pipefail
umask 022
# Scope: Alpine JPEG XL layer. Archive digests bind the same immutable upstream URLs used by its verified focused build.
phase() {
  local name="$1" rc
  shift
  printf 'BASE2_JXL_PHASE %s started\n' "$name"
  if "$@"; then
    printf 'BASE2_JXL_PHASE %s passed\n' "$name"
  else
    rc=$?
    printf 'BASE2_JXL_PHASE %s failed exit=%s\n' "$name" "$rc"
    return "$rc"
  fi
}
receive() {
  local label="$1" url="$2" expected="$3" destination="$4" strip="$5"
  local archive="$work/archives/$label.tar.gz"
  phase "$label-download" curl --proto '=https' --proto-redir '=https' --fail --location --show-error --silent --connect-timeout 15 --max-time 60 "$url" --output "$archive" || return
  printf '%s  %s\n' "$expected" "$archive" | phase "$label-checksum" sha256sum --strict -c - || return
  mkdir -p "$destination" || return
  phase "$label-extract" tar -xzf "$archive" --no-same-owner --no-same-permissions --strip-components="$strip" -C "$destination"
}
work="$(mktemp -d)"
trap 'rm -rf -- "$work"' EXIT
mkdir "$work/archives"
receive libjxl https://github.com/libjxl/libjxl/archive/refs/tags/v0.11.2.tar.gz ab38928f7f6248e2a98cc184956021acb927b16a0dee71b4d260dc040a4320ea "$work/jxl" 1
cd "$work/jxl"
# Dependency hashes were observed on pinned upstream commit URLs in the download-only diagnostic.
receive testdata https://github.com/libjxl/testdata/tarball/873045a9c42ed60721756e26e2a6b32e17415205 3644b42f18833b1b19bb33733de7611aadc52b95e1c697820770b2145051f838 testdata 1
receive brotli https://github.com/google/brotli/tarball/36533a866ed1ca4b75cf049f4521e4ec5fe24727 0fda89edab0894a7ef19e0f50ecc678277d8892d1b7d232c72f95ec010c067b1 third_party/brotli 1
receive googletest https://github.com/google/googletest/tarball/6910c9d9165801d8827d628cb72eb7ea9dd538c5 061303e831f819b3bc62cc3f2602f06b7c8a88f3ff69f855bf5d52112cde1bf4 third_party/googletest 1
receive highway https://github.com/google/highway/tarball/457c891775a7397bdb0376bb1031e6e027af1c48 666239316815dc8c04a38e56fc9ca18a1fca6a4c46dfe774e9ec2a16c6d2a26d third_party/highway 1
# skcms is disabled by the exact options below. The earlier builder layer supplies Little CMS.
# The verified 2.19.1 source publishes pkg-config version 2.19 (AC_INIT).
verify_system_lcms() {
  pkg-config --exact-version=2.19 lcms2 &&
    test "$(pkg-config --variable=libdir lcms2)" = /usr/local/lib &&
    test -s /usr/local/lib/liblcms2.a
}
phase system-lcms-version verify_system_lcms
receive sjpeg https://github.com/webmproject/sjpeg/tarball/94e0df6d0f8b44228de5be0ff35efb9f946a13c9 6def8a0fa117602ff851aa1912505b1db4247dee0e485e09d89b6f103e8575e4 third_party/sjpeg 1
receive zlib https://github.com/madler/zlib/tarball/51b7f2abdade71cd9bb0e7a373ef2610ec6f9daf 6a75cb7a6ea7fb9326798b1b993005bf94014f7da44fc910f2009b5cb3af7138 third_party/zlib 1
receive libpng https://github.com/glennrp/libpng/tarball/872555f4ba910252783af1507f9e7fe1653be252 8ab32e82d344aebe66518c7a2920f2f8f13415199ac9fb17d399d18940498224 third_party/libpng 1
receive libjpeg-turbo https://github.com/libjpeg-turbo/libjpeg-turbo/tarball/8ecba3647edb6dd940463fedf38ca33a8e2a73d1 80eb5aae96d566c56ff3a1c1196928efd56253948a30f9a8db5bf344968c6fee third_party/libjpeg-turbo 1
phase configure cmake -B build \
    -G"Unix Makefiles" \
    -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_VERBOSE_MAKEFILE=ON \
    -DCMAKE_INSTALL_LIBDIR=lib \
    -DCMAKE_INSTALL_PREFIX=/usr/local \
    -DBUILD_SHARED_LIBS=OFF \
    -DBUILD_TESTING=OFF \
    -DJPEGXL_ENABLE_PLUGINS=OFF \
    -DJPEGXL_ENABLE_BENCHMARK=OFF \
    -DJPEGXL_ENABLE_COVERAGE=OFF \
    -DJPEGXL_ENABLE_EXAMPLES=OFF \
    -DJPEGXL_ENABLE_FUZZERS=OFF \
    -DJPEGXL_ENABLE_SJPEG=OFF \
    -DJPEGXL_ENABLE_SKCMS=OFF \
    -DJPEGXL_ENABLE_VIEWERS=OFF \
    -DJPEGXL_FORCE_SYSTEM_GTEST=ON \
    -DJPEGXL_FORCE_SYSTEM_BROTLI=ON \
    -DJPEGXL_FORCE_SYSTEM_HWY=OFF
phase build cmake --build build -j"$(nproc)"
phase install cmake --install build
phase static-libraries test -s /usr/local/lib/libjxl.a
