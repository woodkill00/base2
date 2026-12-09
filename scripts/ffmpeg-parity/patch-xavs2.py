"""Apply two type-compatible private fixes to the hash-pinned xavs2 release."""
from pathlib import Path

REPLACEMENTS = (
    (Path('../../source/encoder/encoder.c'),
     b'encoder_aec_encode_one_frame(xavs2_t *h)\r\n{\r\n',
     b'encoder_aec_encode_one_frame(void *opaque)\r\n{\r\n    xavs2_t *h = opaque;\r\n'),
    (Path('../../source/encoder/parameters.c'),
     b'static char *xavs2_get_configs(int argc, const char * const *argv)\r\n',
     b'static char *xavs2_get_configs(int argc, char * const *argv)\r\n'),
)
updates = []
for path, old, new in REPLACEMENTS:
    content = path.read_bytes()
    if content.count(old) != 1:
        raise SystemExit(f'unexpected pinned xavs2 source: {path.name}')
    updates.append((path, content.replace(old, new)))
for path, content in updates:
    path.write_bytes(content)
