"""Optional preparation of ordered Fontconfig consumers for the next trial."""
import argparse
from pathlib import Path

from link_variant import link_variant


def font_order_variant(source: bytes) -> str:
    # Retain the original SHA check and the private linker evidence path.
    recipe = link_variant(source)

    def patch(old, new):
        nonlocal recipe
        if recipe.count(old) != 1:
            raise ValueError(f"Expected exactly one font-stack marker: {old!r}")
        recipe = recipe.replace(old, new, 1)

    # Fontconfig does not require HarfBuzz; later Cairo/Pango do. Ensure they
    # cannot pick the old package before the reviewed Fontconfig is installed.
    fontconfig_start = recipe.index("COPY verified/fontconfig-2.17.1.tar.xz ")
    fontconfig_end = recipe.index("COPY --chmod=0755 link_with_map.sh ", fontconfig_start)
    fontconfig = recipe[fontconfig_start:fontconfig_end]
    if not fontconfig.endswith("\n") or "\nARG " in fontconfig:
        raise ValueError("Unexpected Fontconfig build stage")
    patch(recipe[fontconfig_start:fontconfig_end], "")
    bs = " " + chr(92) + "\n"
    fc_identity = (
        '  test "$(pkg-config --modversion fontconfig)" = 2.17.1 &&' + bs
        + '  test "$(pkg-config --variable=libdir fontconfig)" = /usr/local/lib &&' + bs
        + '  test -f /usr/local/lib/libfontconfig.a &&' + bs
    )
    verify_before = (
        "RUN --network=none set -eu;" + bs
        + fc_identity
        + "  echo BASE2_FONTCONFIG 2.17.1 libxml2 /usr/local/lib\n\n"
    )
    patch("ARG CAIRO_VERSION=1.18.4\n",
          fontconfig + verify_before + "ARG CAIRO_VERSION=1.18.4\n")
    pango_setup = ('  tar $TAR_OPTS pango.tar.xz && cd pango-* &&' + bs
                   + "  meson setup build" + bs)
    patch(pango_setup, pango_setup.removesuffix("  meson setup build" + bs)
          + fc_identity + '  pkg-config --exists cairo-ft &&' + bs
          + "  meson setup build --wrap-mode=nofallback" + bs)
    end_pango = '    -Dgtk_doc=false &&' + bs + '  ninja -j4 -vC build install'
    patch(end_pango, end_pango + ' &&' + bs
          + '  pkg-config --exists pangoft2 pangocairo &&' + bs
          + '  echo BASE2_FONT_RENDER_CONFIGURED fontconfig-2.17.1 pangoft2 pangocairo')
    patch("  libfreetype: env.FREETYPE_VERSION," + bs,
          "  libfreetype: env.FREETYPE_VERSION," + bs
          + "  cairo: env.CAIRO_VERSION," + bs + "  pango: env.PANGO_VERSION," + bs
          + "  glib: env.GLIB_VERSION," + bs)
    return recipe


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    with args.output.open("x") as handle:
        handle.write(font_order_variant(args.source.read_bytes()))
