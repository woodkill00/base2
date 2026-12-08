"""Switch only the already authenticated link-verified 9.0.3 recipe to signed FFmpeg 9.1."""
import hashlib
from pathlib import Path
import sys

path = Path(sys.argv[1])
raw = path.read_bytes()
assert hashlib.sha256(raw).hexdigest() == "b603664b860c35e963243556b8c7427159ed76bb79a7d98b72e4ed2fd6d11afb", "unexpected base recipe"
out = (raw.replace(b"ARG FFMPEG_VERSION=9.0.3", b"ARG FFMPEG_VERSION=9.1")
       .replace(b"ffmpeg-9.0.3.tar.xz", b"ffmpeg-9.1.tar.xz")
       .replace(b"cd ffmpeg-9.0.3 &&", b"cd ffmpeg-9.1 &&")
       .replace(b"ca9648b3add91f598ae8fecdddc18d8e58adc210efff22fd14a3ed39664aa7da", b"1a4d394ae63d190a526cd052eb4415c156b5c5e2df37efab41a7de0b8fde2433"))
assert hashlib.sha256(out).hexdigest() == "fa08c9a286b772caf422aeccecf4eb391fe7b1c9ebc9e076c5837219bc633563", "unexpected FFmpeg 9.1 recipe"
path.write_bytes(out)
