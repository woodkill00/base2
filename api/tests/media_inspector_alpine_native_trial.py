"""Run bounded native smoke checks on the isolated Alpine runtime component."""
import base64
import hashlib
import importlib
import importlib.metadata
import importlib.util
import io
import json
import os
from pathlib import Path
import ssl

from PIL import Image
from cryptography.hazmat.backends.openssl.backend import backend
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from api.services.media_inspector_pdf import generate_inspector_pdf_preview, inspector_qpdf_version


def smoke():
    lock = json.loads(Path('/usr/local/share/base2/media-inspector-alpine.lock.json').read_text())
    uid, gid, groups = os.geteuid(), os.getegid(), os.getgroups()
    print(json.dumps({'phase': 'python-runtime-credential-check', 'effectiveUid': uid,
                      'effectiveGid': gid, 'supplementaryGroupCount': len(groups)},
                     sort_keys=True), flush=True)
    assert uid == 65534, 'Unexpected effective UID'
    assert gid == 65534, 'Unexpected effective GID'
    assert not groups, 'Unexpected supplementary groups'
    status = dict(line.split(':', 1) for line in Path('/proc/self/status').read_text().splitlines())
    assert status['NoNewPrivs'].strip() == '1'
    assert all(int(status[key], 16) == 0 for key in ('CapBnd', 'CapEff', 'CapPrm', 'CapAmb', 'CapInh'))
    for name in ('pyexpat', '_elementtree', 'pypdf', 'pip', 'ensurepip'):
        assert importlib.util.find_spec(name) is None
    for name in ('_ssl', '_hashlib', '_ctypes', '_cffi_backend', 'PIL._imaging', 'cryptography.hazmat.bindings._rust'):
        importlib.import_module(name)
    assert not Path('/var/lib/dpkg/status').exists()
    assert Path('/lib/ld-musl-x86_64.so.1').exists()
    assert all(not list(Path('/usr/lib').rglob(name)) for name in ('libc.so.6', 'libexpat.so*'))
    assert ssl.OPENSSL_VERSION.split()[1] == '3.5.10'
    assert backend.openssl_version_text().split()[1] == lock['wheelOpenSSL']['version']
    assert importlib.metadata.version('cryptography') == lock['wheelOpenSSL']['parentVersion']
    key = Ed25519PrivateKey.generate()
    content = b'Base2 native receipt'
    key.public_key().verify(key.sign(content), content)
    out = io.BytesIO()
    Image.new('RGB', (2, 2), color='red').save(out, format='PNG')
    with Image.open(io.BytesIO(out.getvalue())) as view:
        assert view.getpixel((1, 1)) == (255, 0, 0)
    pdf = base64.b64decode(
        'JVBERi0xLjQKMSAwIG9iago8PCAvVHlwZSAvQ2F0YWxvZyAvUGFnZXMgMiAwIFIgPj4KZW5kb2JqCjIgMCBvYmoKPDwgL1R5cGUgL1BhZ2VzIC9Db3VudCAxIC9LaWRzIFszIDAgUl0gPj4KZW5kb2JqCjMgMCBvYmoKPDwgL1R5cGUgL1BhZ2UgL1BhcmVudCAyIDAgUiAvTWVkaWFCb3ggWzAgMCA3MiA3Ml0gL1Jlc291cmNlcyA8PCA+PiA+PgplbmRvYmoKeHJlZgowIDQKMDAwMDAwMDAwMCA2NTUzNSBmIAowMDAwMDAwMDA5IDAwMDAwIG4gCjAwMDAwMDAwNTggMDAwMDAgbiAKMDAwMDAwMDExNSAwMDAwMCBuIAp0cmFpbGVyCjw8IC9TaXplIDQgL1Jvb3QgMSAwIFIgPj4Kc3RhcnR4cmVmCjIwMQolJUVPRgo=')
    assert inspector_qpdf_version() == '12.4.3'
    assert generate_inspector_pdf_preview(content=pdf).content.startswith(b'%PDF-')
    shared = Path(importlib.import_module('cryptography.hazmat.bindings._rust').__file__)
    print(json.dumps({'openssl': ssl.OPENSSL_VERSION, 'wheelOpenSSL': backend.openssl_version_text(),
                      'wheelElfSha256': hashlib.sha256(shared.read_bytes()).hexdigest(),
                      'uid': os.geteuid(), 'qpdf': '12.4.3', 'sslPdfWheelAndPrivilegeSmoke': 'passed'}, sort_keys=True))


if __name__ == '__main__':
    smoke()
