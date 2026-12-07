"""Replace one exact upstream JPEG XL build block without changing CMake options."""
from pathlib import Path
import sys


def replace_jxl(source: str) -> str:
    start = source.index("ARG LIBJXL_VERSION=0.11.2\n")
    end = source.index("# workaround for ffmpeg configure script", start)
    old = source[start:end]
    if (
        source.count("ARG LIBJXL_VERSION=0.11.2\n") != 1
        or old.count("./deps.sh") != 1
        or old.count("-DJPEGXL_ENABLE_SKCMS=OFF") != 1
        or old.count("cmake --install build") != 1
        or "ab38928f7f6248e2a98cc184956021acb927b16a0dee71b4d260dc040a4320ea" not in old
    ):
        raise ValueError("unexpected pinned JPEG XL block")
    insert = (
        "ARG LIBJXL_VERSION=0.11.2\n"
        "COPY jpeg-xl-layer.sh /base2-jpeg-xl-layer.sh\n"
        "RUN bash /base2-jpeg-xl-layer.sh\n\n"
    )
    return source[:start] + insert + source[end:]


if __name__ == "__main__":
    path = Path(sys.argv[1])
    path.write_text(replace_jxl(path.read_text()))
