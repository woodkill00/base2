#!/usr/bin/env bash
# Reproduce the signed Alpine 3.24 package's source patches plus its upstream fix.
# Fetch only exact reviewed inputs; compile in an isolated builder, not here.
set -euo pipefail
umask 077
if [[ $# != 1 || -e "$1" ]]; then
  echo "usage: $0 NEW_INPUT_DIRECTORY" >&2
  exit 2
fi
dest="$(realpath -m -- "$1")"
stage="$(mktemp -d -- "$(dirname -- "$dest")/.freetype-inputs.XXXXXX")"
trap 'rm -rf -- "$stage"' EXIT
cd -- "$stage"
aports=https://gitlab.alpinelinux.org/alpine/aports/-/raw/ad16b0afc1a315c4095a75ff72ebbe3cfa29b671/main/freetype
fetch() {
  curl --proto '=https' --proto-redir '=https' --max-time 60 --retry 1 -fsSL "$1" -o "$2"
}
fetch https://download.savannah.gnu.org/releases/freetype/freetype-2.14.3.tar.xz source.tar.xz
for patch in pcf-family-names subpixel table-validation-modules; do
  fetch "$aports/$patch.patch" "$patch.patch"
done
fetch https://gitlab.freedesktop.org/freetype/freetype/-/commit/f3ca71c9900fe860849b3163a6e2c1e765b291d9.patch upstream-fix.patch
cat > Alpine.sha512 <<'SUM'
43de86ea70b4b47f6efaae67f3440f65a24ffac29dc6d11203a9764e4f1a749ce1ba7645acd23525220b3ba12ddad8687b962b9f1254e2c0a86070854e85d5a0  source.tar.xz
78ad6b1de388d3986fd5a51a7076b0a9d782733e85f400fc8c070b40e5e48130a562a67a7a9b251169b74ae052f571ea8e6b0f9435c271520d93dd72c1845d59  pcf-family-names.patch
55fb06dbc7cc950129a99d9fd5480397b3e0720f32ab65fb3893768ed40e2de27be2cfd52ec6da490f79c79b4ddfecd0b7efcd32da4a95f2666a6b67a3cd9a31  subpixel.patch
580fe59acddfd41966e387bdb6a88336b8bc119cc3d60d8689be20c96fb0dd07c5138ea31f6cb9c854f497ecb41c3adc49eb3ec16a34b2e010e8294851770763  table-validation-modules.patch
SUM
printf '%s  %s\n' 42ca9cdf2da27ac0f5054bc96bf08b122e96f25116372712b0e37bd3ec350d89 upstream-fix.patch > Upstream.sha256
sha512sum --strict -c Alpine.sha512
sha256sum --strict -c Upstream.sha256

# Verify applicability in Alpine's exact order. Do not put unpacked sources,
# logs or binaries in exported inputs.
mkdir test-source
tar -xJf source.tar.xz -C test-source --strip-components=1
for patch in pcf-family-names subpixel table-validation-modules; do
  printf "Applying Alpine patch: %s\n" "$patch"
  patch --batch --forward -d test-source -p1 < "$stage/$patch.patch"
done
git -C test-source apply --check "$stage/upstream-fix.patch"
git -C test-source apply "$stage/upstream-fix.patch"
git -C test-source apply --reverse --check "$stage/upstream-fix.patch"
rm -rf -- test-source
mv -nT -- "$stage" "$dest"
test ! -d "$stage"
