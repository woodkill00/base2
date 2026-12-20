"""Generate the one admitted backport recipe from the exact stock recipe."""
from hashlib import sha256
from pathlib import Path
import sys

STOCK = '54dd164c0c41e3ab5fee306d48ee398433b421be9ce543908f4de8a2c72bdfbb'
PATCHED = 'd6796662217df5c988716a5612c23b768f1aca4cfa122fbf89278be35f83e7be'
PATCH = '215fe581e8395eee6448b3ad0ca75c2947c35e1ee090199961318f809e1901be'
ADAPTER = 'f93c768465064310d35ca73a813fe7ce5fde92b931eb1d8ebac10b22aae1561c'
RECEIPT = '4bbb54fddb04fc07777bfb4875953f0cfb52fb13f05085424fd8cfbd1ec07ed3'

def checked(path, digest, limit):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > limit:
        raise ValueError("missing or oversized exact FFmpeg input")
    data = path.read_bytes()
    if sha256(data).hexdigest() != digest:
        raise ValueError("unrecognized exact FFmpeg input")
    return data

def transform(raw):
    if sha256(raw).hexdigest() != STOCK:
        raise ValueError("unexpected stock FFmpeg recipe")
    rules = ((b'COPY verified/ffmpeg-9.1.tar.xz /base2-verified/ffmpeg-9.1.tar.xz\n', b'COPY verified/ffmpeg-9.1.tar.xz /base2-verified/ffmpeg-9.1.tar.xz\nCOPY verified/ffmpeg-base2-backport.patch /base2-verified/ffmpeg-base2-backport.patch\nCOPY apply-backport.sh /base2-apply-ffmpeg-backport.sh\n'), (b"  echo '1a4d394ae63d190a526cd052eb4415c156b5c5e2df37efab41a7de0b8fde2433  /base2-verified/ffmpeg-9.1.tar.xz' | sha256sum -c - && \\\n", b'  test "$FFMPEG_VERSION" = 9.1 && \\\n  echo \'1a4d394ae63d190a526cd052eb4415c156b5c5e2df37efab41a7de0b8fde2433  /base2-verified/ffmpeg-9.1.tar.xz\' | sha256sum -c - && \\\n'), (b'  tar $TAR_OPTS /base2-verified/ffmpeg-9.1.tar.xz && cd ffmpeg-9.1 && \\\n', b'  tar $TAR_OPTS /base2-verified/ffmpeg-9.1.tar.xz && cd ffmpeg-9.1 && \\\n  sh /base2-apply-ffmpeg-backport.sh /base2-verified/ffmpeg-base2-backport.patch /base2-verified/ffmpeg-source-provenance.json && \\\n'))
    for old, new in rules:
        if raw.count(old) != 1:
            raise ValueError("FFmpeg recipe anchor missing or ambiguous")
        raw = raw.replace(old, new)
    raw += b'FROM parity-export AS source-release-candidate-export\nCOPY --from=parity-link-evidence /base2-verified/ffmpeg-source-provenance.json /ffmpeg-source-provenance.json\n'
    if sha256(raw).hexdigest() != PATCHED:
        raise ValueError("unexpected FFmpeg backport recipe")
    return raw

def main():
    recipe, patch, adapter = map(Path, sys.argv[1:])
    checked(patch, PATCH, 12000)
    checked(adapter, ADAPTER, 8000)
    recipe.write_bytes(transform(checked(recipe, STOCK, 150000)))

if __name__ == "__main__":
    main()
