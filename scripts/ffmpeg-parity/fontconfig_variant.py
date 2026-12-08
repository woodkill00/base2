"""Generate an opt-in Fontconfig/libxml2 variant from the reviewed parity recipe."""
from pathlib import Path
import sys

dockerfile = Path("Dockerfile.candidate")
recipe = dockerfile.read_text()
bs = " " + chr(92) + "\n"


def replace(old, new):
    global recipe
    if recipe.count(old) != 1:
        raise ValueError(f"Expected exactly one reviewed recipe marker: {old!r}")
    recipe = recipe.replace(old, new, 1)


replace("  expat-dev expat-static" + bs, "")
replace("  fontconfig-dev fontconfig-static" + bs,
        "  gperf libxml2-dev=2.13.9-r5 libxml2-static=2.13.9-r5" + bs)
# Replace the upstream unversioned libxml2 package line rather than install twice.
replace("  libxml2-dev libxml2-static" + bs, "")
replace("ARG FFMPEG_VERSION=9.0.3\n", """COPY verified/fontconfig-2.17.1.tar.xz /base2-verified/fontconfig-2.17.1.tar.xz
RUN --network=none mkdir /tmp/base2-fontconfig && cd /tmp/base2-fontconfig && \\
  tar -xJf /base2-verified/fontconfig-2.17.1.tar.xz && \\
  meson setup out fontconfig-2.17.1 --prefix=/usr/local --libdir=lib --wrap-mode=nodownload \\
    -Ddefault_library=static -Dprefer_static=true -Dxml-backend=libxml2 \\
    -Ddoc=disabled -Dtests=disabled -Dnls=disabled -Dfontations=disabled && \\
  ninja -j4 -C out install && \\
  pkg-config --static --libs fontconfig > /tmp/base2-fontconfig-flags && \\
  grep -E '(^| )-lxml2( |$)' /tmp/base2-fontconfig-flags && \\
  ! grep -E '(^| )-lexpat( |$)' /tmp/base2-fontconfig-flags
ARG FFMPEG_VERSION=9.0.3
""")
replace("  --enable-fontconfig" + bs, "  --enable-fontconfig" + bs + "  --disable-stripping" + bs)
replace("  EXPAT_VERSION=$(pkg-config --modversion expat)" + bs, "")
replace("  expat: env.EXPAT_VERSION," + bs, '  fontconfig_xml_backend: "libxml2",' + bs)
replace("&& echo BASE2_FFMPEG_CONFIGURE_OK && make -j4 install", """&& echo BASE2_FFMPEG_CONFIGURE_OK && make -j4 install

# Inspect both outputs before stripping. A failed closure check stops assembly.
RUN --network=none set -eu; \\
  for b in ffmpeg ffprobe; do \\
    nm --defined-only "/usr/local/bin/$b" > "/tmp/$b.static-symbols"; \\
    ! grep -Eq ' [tT] XML_[A-Za-z0-9_]+$' "/tmp/$b.static-symbols"; \\
    if [ "$b" = ffmpeg ]; then grep -Eq ' [tT] xmlParseChunk$' "/tmp/$b.static-symbols"; fi; \\
    sha256sum "/tmp/$b.static-symbols"; \\
    strip --strip-unneeded "/usr/local/bin/$b"; \\
  done; \\
  printf '%s\\n' '{"backend":"libxml2","ffmpegNoExpatSymbols":true,"ffprobeNoExpatSymbols":true}' > /ffmpeg-static-xml.json
""")
replace("COPY --from=builder /usr/local/bin/ffmpeg /usr/local/bin/ffprobe /versions.json /",
        "COPY --from=builder /usr/local/bin/ffmpeg /usr/local/bin/ffprobe /versions.json /ffmpeg-static-xml.json /")
if len(sys.argv) != 1:
    raise SystemExit("No arguments permitted")
dockerfile.write_text(recipe)
