"""Exact-source local fixture HTTPS portal; never imported by the Base2 app."""
from __future__ import annotations

import asyncio
from hashlib import sha256
from hmac import compare_digest
from http.server import BaseHTTPRequestHandler
import os
from pathlib import Path
import re
import ssl
from urllib.parse import parse_qs

from api.security.wizard_preview_local_broker import BrowserRequestProofs, Endpoint, _LocalServer
from canonical_fixture_helper import authenticate_for_fixture

_FORM = (b'<!doctype html><html lang="en"><title>Local authentication fixture</title>'
         b'<main><h1>Local authentication fixture</h1><form action="/signin" method="post">'
         b'<label for="fixture-account">Account</label><select id="fixture-account" name="scene"><option value="owner_a">Owner A</option>'
         b'<option value="owner_b">Owner B</option><option value="admin_a">Admin A</option>'
         b'</select><label>Password <input name="password" type="password" maxlength="100" '
         b'autocomplete="off"></label><label>Verification code <input name="totp" maxlength="6" '
         b'autocomplete="off"></label><button type="submit">Sign in</button></form></main></html>')
_ACCOUNTS = {"owner_a": ("m1-owner-a@example.invalid", "m1-fixture-a"),
             "owner_b": ("m1-owner-b@example.invalid", "m1-fixture-b"),
             "admin_a": ("m1-admin-a@example.invalid", "m1-fixture-a")}


def make_portal(endpoint: Endpoint, certificate: Path, key: Path,
                proofs: BrowserRequestProofs, expected_peer: str,
                retain_witness, diagnostic) -> _LocalServer:
    """Only accepts a prevalidated trusted-browser key from inherited supervisor IPC.

    retain_witness and diagnostic are private, bounded fixture-only callbacks;
    never emit or serialize a witness or arbitrary diagnostic payload. This
    portal has no preview resource, auth session export, relay, or redirects.
    """
    if (os.environ.get("ENV") != "test"
      or os.environ.get("BASE2_M1_DISPOSABLE_CANONICAL_AUTH") != "1"
      or endpoint.host != "127.0.0.1"
      or type(proofs) is not BrowserRequestProofs
      or not re.fullmatch("[a-f0-9]{64}", expected_peer)):
        raise RuntimeError("local_fixture_guard")
    leaf = ssl.PEM_cert_to_DER_cert(certificate.read_text(encoding="ascii"))
    if not compare_digest(sha256(leaf).hexdigest(), endpoint.leaf_sha256):
        raise RuntimeError("local_fixture_leaf_guard")
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.minimum_version = ssl.TLSVersion.TLSv1_2
    tls.load_cert_chain(certificate, key)
    context = object()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"
        server_version = "Base2M1Fixture"
        sys_version = ""

        def log_message(self, *args):
            pass

        def send_error(self, code, message=None, explain=None):
            self.reply(404)

        def reply(self, status, payload=b""):
            self.close_connection = True
            self.send_response(status)
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Content-Type", "text/html; charset=utf-8" if payload else "text/plain")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "same-origin")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cross-Origin-Opener-Policy", "same-origin")
            self.send_header("Content-Security-Policy",
                             "default-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
            self.end_headers()
            if payload and self.command != "HEAD":
                self.wfile.write(payload)

        def common(self):
            return (isinstance(self.connection, ssl.SSLSocket) and self.client_address[0] == "127.0.0.1"
                    and self.headers.get_all("Host") == [endpoint.authority]
                    and not any(k.lower() in {"authorization", "cookie", "forwarded", "transfer-encoding"}
                        or k.lower().startswith("x-forwarded-") for k in self.headers))

        def bound(self, body):
            peer = proofs.verify("portal", self.command, self.path, body,
                                 self.headers.get_all(BrowserRequestProofs.HEADER))
            return isinstance(peer, str) and compare_digest(peer, expected_peer)

        def do_GET(self):
            if (self.path != "/" or not self.common() or not self.bound(b"")
                or self.headers.get_all("Content-Length") not in (None, ["0"])):
                return self.reply(404)
            return self.reply(200, _FORM)

        do_HEAD = do_GET

        def do_POST(self):
            if (self.path != "/signin" or not self.common()
                or self.headers.get_all("Origin") != [endpoint.origin]
                or self.headers.get_all("Content-Type") != ["application/x-www-form-urlencoded"]):
                return self.reply(404)
            counts = self.headers.get_all("Content-Length")
            if not counts or len(counts) != 1 or not re.fullmatch("[0-9]{1,3}", counts[0]):
                return self.reply(404)
            length = int(counts[0])
            if not 0 < length <= 256:
                return self.reply(404)
            body = self.rfile.read(length)
            if len(body) != length or not self.bound(body):
                return self.reply(404)
            try:
                fields = parse_qs(body.decode("ascii"), strict_parsing=True, keep_blank_values=True,
                                  max_num_fields=3, encoding="utf-8", errors="strict")
                if set(fields) != {"scene", "password", "totp"} or any(len(x) != 1 for x in fields.values()):
                    return self.reply(404)
                email, site = _ACCOUNTS[fields["scene"][0]]
                password, totp = fields["password"][0], fields["totp"][0]
                if not re.fullmatch("[A-Za-z0-9_+=-]{24,100}", password) or not re.fullmatch("[0-9]{0,6}", totp):
                    return self.reply(404)
                diagnostic("canonical_invoked")
                witness = asyncio.run(authenticate_for_fixture(expected_context=context,
                    verified_context=context, trusted_scope={"type":"http", "method":"POST",
                    "path":"/signin", "scheme":"https", "client":self.client_address},
                    site=site, email=email, password=password, totp=totp or None, diagnostic=diagnostic))
                if witness is not None:
                    retain_witness(fields["scene"][0], witness)
                    diagnostic("canonical_owner_witness")
                    return self.reply(204)
                diagnostic("canonical_denied")
            except Exception:
                diagnostic("canonical_fixture_error")
            return self.reply(404)

    return _LocalServer(endpoint, Handler, tls)
