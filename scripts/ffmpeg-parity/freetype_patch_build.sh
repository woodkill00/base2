#!/bin/sh
# Invoked as root inside the pinned Alpine builder, without network access.
set -eu
src=/base2-verified/freetype
target=/usr/local
cd "$src"
printf '%s  %s\n' a0045c4dcc65b1ba3a568f06f82b9951075ea05bec13635c525c32dc06b506af Alpine.sha512 | sha256sum -c -
sha512sum -c Alpine.sha512
printf '%s  %s\n' 42ca9cdf2da27ac0f5054bc96bf08b122e96f25116372712b0e37bd3ec350d89 upstream-fix.patch | sha256sum -c -
reference=/usr/include/freetype2/freetype/config/ftoption.h
test -f "$reference"
test ! -e /usr/lib/libfreetype.a
hb=disabled
if grep -Eq '^#define[[:space:]]+FT_CONFIG_OPTION_USE_HARFBUZZ_DYNAMIC([[:space:]]|$)' "$reference"; then
    hb=dynamic
elif grep -Eq '^#define[[:space:]]+FT_CONFIG_OPTION_USE_HARFBUZZ([[:space:]]|$)' "$reference"; then
    echo "Signed FreeType recipe unexpectedly requires a linked HarfBuzz archive" >&2
    exit 2
fi
dir="$(mktemp -d)"
trap 'rm -rf "$dir"' EXIT
tar -xJf source.tar.xz --strip-components=1 -C "$dir"
for p in pcf-family-names subpixel table-validation-modules; do
    patch --batch --forward -d "$dir" -p1 < "$src/$p.patch"
done
git -C "$dir" apply --check "$src/upstream-fix.patch"
git -C "$dir" apply "$src/upstream-fix.patch"
git -C "$dir" apply --reverse --check "$src/upstream-fix.patch"
meson setup "$dir/out" "$dir" --prefix="$target" --libdir=lib --wrap-mode=nofallback \
    --buildtype=release -Ddefault_library=static -Dprefer_static=true -Dtests=disabled \
    -Dzlib=system -Dbzip2=enabled -Dpng=enabled -Dbrotli=enabled -Dharfbuzz="$hb"
meson compile -C "$dir/out" -j 4
meson install -C "$dir/out" --no-rebuild
test "$(pkg-config --variable=libdir freetype2)" = "$target/lib"
test -f "$target/lib/libfreetype.a"
check_defines() {
    sed -nE 's/^#define[[:space:]]+(FT_CONFIG_OPTION_(USE_(ZLIB|LZW|BZIP2|PNG|BROTLI|HARFBUZZ|HARFBUZZ_DYNAMIC)|SYSTEM_ZLIB))([[:space:]].*)?$/\1/p' "$1" | sort -u
}
check_defines "$reference" > "$dir/alpine-options"
check_defines "$target/include/freetype2/freetype/config/ftoption.h" > "$dir/patched-options"
diff -u "$dir/alpine-options" "$dir/patched-options"
printf 'BASE2_FREETYPE_APPLIED version=2.14.3 upstream=f3ca71c9900fe860849b3163a6e2c1e765b291d9 sha256=%s\n' \
    "$(sha256sum "$target/lib/libfreetype.a" | cut -d ' ' -f 1)"
