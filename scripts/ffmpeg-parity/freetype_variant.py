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
