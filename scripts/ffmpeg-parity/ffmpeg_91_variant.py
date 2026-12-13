"""Switch only the already authenticated link-verified 9.0.3 recipe to signed FFmpeg 9.1."""
import hashlib
from pathlib import Path
import sys

path = Path(sys.argv[1])
raw = path.read_bytes()
assert hashlib.sha256(raw).hexdigest() == "d7edadc00d583a633495c3591e5659c4abc5d61303b19454c63dc2f898c150c8", "unexpected base recipe"
out = (raw.replace(b"ARG FFMPEG_VERSION=9.0.3", b"ARG FFMPEG_VERSION=9.1")
       .replace(b"ffmpeg-9.0.3.tar.xz", b"ffmpeg-9.1.tar.xz")
       .replace(b"cd ffmpeg-9.0.3 &&", b"cd ffmpeg-9.1 &&")
       .replace(b"ca9648b3add91f598ae8fecdddc18d8e58adc210efff22fd14a3ed39664aa7da", b"1a4d394ae63d190a526cd052eb4415c156b5c5e2df37efab41a7de0b8fde2433"))
assert hashlib.sha256(out).hexdigest() == "54dd164c0c41e3ab5fee306d48ee398433b421be9ce543908f4de8a2c72bdfbb", "unexpected FFmpeg 9.1 recipe"
path.write_bytes(out)
