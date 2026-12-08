"""Prepare an isolated link-evidence recipe from the exact no-Expat recipe."""
import argparse
import hashlib
from pathlib import Path


BASE_SHA256 = "9b1cecbb806b505067733c767ceecf8107b16500fec115a50a8e40dd727db59f"


def link_variant(source: bytes) -> str:
    if hashlib.sha256(source).hexdigest() != BASE_SHA256:
        raise ValueError("Expected the reviewed no-Expat FFmpeg recipe")
    recipe = source.decode("utf-8")

    def patch(marker, replacement):
        nonlocal recipe
        if recipe.count(marker) != 1:
            raise ValueError(f"Expected exactly one recipe marker: {marker!r}")
        recipe = recipe.replace(marker, replacement, 1)

    patch("ARG FFMPEG_VERSION=9.0.3\n", """COPY --chmod=0755 link_with_map.sh /base2-final-ffmpeg-cc
RUN ln -s /base2-final-ffmpeg-cc /base2-final-ffmpeg-cxx
COPY link_receipt.py link_origins.py /base2-link/
ARG FFMPEG_VERSION=9.0.3
""")
    bs = " " + chr(92) + "\n"
    patch("  --pkg-config-flags=\"--static\"" + bs,
          "  --cc=/base2-final-ffmpeg-cc" + bs + "  --cxx=/base2-final-ffmpeg-cxx" + bs
          + "  --pkg-config-flags=\"--static\"" + bs)
    patch("FROM scratch AS parity-export\n", """# Keep maps and APK database local to the builder.
FROM builder AS parity-link-evidence
RUN --network=none set -eu; \\
  phase() { step="$1"; shift; printf 'BASE2_LINK_PHASE %s started\\n' "$step"; \\
    if "$@"; then printf 'BASE2_LINK_PHASE %s passed\\n' "$step"; \\
    else rc=$?; printf 'BASE2_LINK_PHASE %s failed exit=%s\\n' "$step" "$rc"; return "$rc"; fi; }; \\
  phase jpeg-xl-metadata test "$(jq -r .libjxl /versions.json)" = 0.11.2; \\
  for b in ffmpeg ffprobe; do \\
    d=/tmp/base2-final-link-maps; \\
    if [ -f "$d/${b}_g.map" ]; then \\
      test ! -e "$d/$b.map"; \\
      token="$d/${b}_g"; \\
    else token="$d/$b"; fi; \\
    phase "$b-receipt" python3 /base2-link/link_receipt.py --apk --map "$token.map" \\
      --link-root "$(cat "$token.cwd")" --binary "/usr/local/bin/$b" \\
      --output "/$b.link.json"; \\
  done; \\
  result=0; \\
  python3 /base2-link/link_origins.py --versions /versions.json --apk-db /lib/apk/db/installed \\
    --ffmpeg /usr/local/bin/ffmpeg --ffmpeg-receipt /ffmpeg.link.json \\
    --ffprobe /usr/local/bin/ffprobe --ffprobe-receipt /ffprobe.link.json \\
    --output /linked-origins.json || result=$?; \\
  phase origin-ledger-present test -s /linked-origins.json; \\
  test "$result" -le 1
FROM scratch AS parity-export
""")
    patch("COPY --from=builder /usr/local/bin/ffmpeg /usr/local/bin/ffprobe /versions.json /ffmpeg-static-xml.json /",
          "COPY --from=parity-link-evidence /usr/local/bin/ffmpeg /usr/local/bin/ffprobe /versions.json "
          "/ffmpeg-static-xml.json /ffmpeg.link.json /ffprobe.link.json /linked-origins.json /")
    return recipe


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    with args.output.open("x") as handle:
        handle.write(link_variant(args.source.read_bytes()))
