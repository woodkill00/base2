"""Generate exact patched-font FFmpeg or quick font-stack-only recipe."""
import argparse
from pathlib import Path

from font_order_variant import font_order_variant


def freetype_variant(source: bytes, *, component: bool) -> str:
    recipe = font_order_variant(source)

    def patch(old, new):
        nonlocal recipe
        if recipe.count(old) != 1:
            raise ValueError(f"Expected exactly one patched-font build marker: {old!r}")
        recipe = recipe.replace(old, new, 1)

    bs = " " + chr(92) + "\n"
    patch("  freetype freetype-dev freetype-static" + bs,
          "  freetype=2.14.3-r0 freetype-dev=2.14.3-r0 patch" + bs)
    patch("  bzip2-dev bzip2-static" + bs,
          "  bzip2-dev bzip2-static" + bs
          + "  libffi-dev=3.8.2-r0 pcre2-dev=10.49-r0 pcre2-static=10.49-r0" + bs
          + "  pixman-dev=0.46.4-r0 pixman-static=0.46.4-r0" + bs)
    patch('  tar $TAR_OPTS glib.tar.xz && cd glib-* &&' + bs,
          '  tar $TAR_OPTS glib.tar.xz && cd glib-* &&' + bs
          + '  test "$(pkg-config --modversion libffi)" = 3.8.2 &&' + bs
          + '  test "$(pkg-config --modversion libpcre2-8)" = 10.49 &&' + bs
          + '  test -f /usr/lib/libffi.a && test -f /usr/lib/libpcre2-8.a &&' + bs
          + '  rm subprojects/libffi.wrap subprojects/pcre2.wrap &&' + bs
          + '  echo BASE2_GLIB_SIGNED_STATIC libffi-3.8.2 pcre2-10.49 &&' + bs)
    patch('    -Dlibmount=disabled &&' + bs + '  ninja -j4 -vC build install',
          '    -Dlibmount=disabled &&' + bs
          + '  test "$(git -C subprojects/proxy-libintl rev-parse HEAD)" = '
          + '33934de09af6a6627eb44e310a8079df009abdbb &&' + bs
          + '  ninja -j4 -vC build install')
    patch('  tar $TAR_OPTS cairo.tar.xz && cd cairo-* &&' + bs,
          '  tar $TAR_OPTS cairo.tar.xz && cd cairo-* &&' + bs
          + '  test "$(pkg-config --modversion pixman-1)" = 0.46.4 &&' + bs
          + '  test -f /usr/lib/libpixman-1.a && rm subprojects/pixman.wrap &&' + bs
          + '  echo BASE2_CAIRO_SIGNED_STATIC pixman-0.46.4 &&' + bs)
    patch("  glib: env.GLIB_VERSION," + bs,
          "  glib: env.GLIB_VERSION," + bs
          + '  glib_proxy_libintl: "33934de09af6a6627eb44e310a8079df009abdbb",' + bs)
    mark = "ARG LIBHARFBUZZ_VERSION=14.3.1\n"
    patch(mark, """COPY verified/freetype/ /base2-verified/freetype/
COPY freetype_patch_build.sh /base2-freetype-patch-build.sh
RUN --network=none /bin/sh /base2-freetype-patch-build.sh

""" + mark)
    patch("  FREETYPE_VERSION=$(pkg-config --modversion freetype2)" + bs,
          "  FREETYPE_VERSION=2.14.3" + bs
          + "  FREETYPE_ARCHIVE_SHA=$(sha256sum /usr/local/lib/libfreetype.a | cut -d ' ' -f 1)" + bs)
    patch("  libfreetype: env.FREETYPE_VERSION," + bs,
          "  libfreetype: env.FREETYPE_VERSION," + bs
          + '  freetype_patch: "f3ca71c9900fe860849b3163a6e2c1e765b291d9",' + bs
          + "  freetype_archive_sha256: env.FREETYPE_ARCHIVE_SHA," + bs)
    if component:
        end = recipe.index("\n# bump: librsvg ")
        recipe = recipe[:end] + """
RUN --network=none pkg-config --exists freetype2 harfbuzz cairo-ft pangoft2 pangocairo && \\
  test "$(pkg-config --modversion fontconfig)" = 2.17.1 && \\
  test "$(pkg-config --variable=libdir freetype2)" = /usr/local/lib
"""
    return recipe


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--component", action="store_true")
    args = parser.parse_args()
    with args.output.open("x") as handle:
        handle.write(freetype_variant(args.source.read_bytes(), component=args.component))
