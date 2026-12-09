"""Default-off supervised loopback preview boundary for a single local pilot.

No existing portal/router imports this module. No public endpoint, DNS, proxy,
browser automation channel, product credentials or subprocess is created here.
The trusted supervisor supplies independently authenticated producer/owner
proofs, registered client-certificate fingerprints and fixed local listeners.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from hashlib import sha256
from hmac import compare_digest, digest as hmac_digest
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import IPv4Address, ip_address
from math import isfinite
from pathlib import Path
import re
import secrets
import ssl
from threading import BoundedSemaphore, RLock
from time import monotonic, time
from types import MappingProxyType
from urllib.parse import parse_qs
from uuid import UUID

from .wizard_preview_admission import (
    BrowserAudience, LedgerProof, PreviewAdmission, PreviewAdmissionDenied,
    PreviewBinding, ProducerProof,
)

_HEX = re.compile(r"[a-f0-9]{64}")
_CONTEXT_KEY = re.compile(r"[A-Za-z0-9_-]{43}")
_MAX_SESSION = 180
_MAX_BODY = 512
_MAX_RESOURCE = 512 * 1024
_KINDS = frozenset({"text/html", "text/javascript", "text/css", "application/json"})
_SAFE_PATH = re.compile(r"/(?:[a-z0-9-]+/)*[a-z0-9_.-]*")
_REQUIRED = frozenset({"portal", "a", "b"})


class PilotUnavailable(ValueError):
    pass


@dataclass(frozen=True)
class Endpoint:
    host: str
    port: int
    leaf_sha256: str = field(repr=False)

    def __post_init__(self):
        try:
            parsed = ip_address(self.host)
        except ValueError:
            raise PilotUnavailable("loopback_endpoint_required") from None
        if (
            type(parsed) is not IPv4Address
            or not parsed.is_loopback
            or str(parsed) != self.host
            or type(self.port) is not int
            or not 1024 <= self.port <= 65535
            or type(self.leaf_sha256) is not str
            or not _HEX.fullmatch(self.leaf_sha256)
        ):
            raise PilotUnavailable("loopback_endpoint_required")

    @property
    def authority(self):
        return f"{self.host}:{self.port}"

    @property
    def origin(self):
        return f"https://{self.authority}"


@dataclass(frozen=True)
class EnrolledContext:
    """Set only through the trusted native supervisor before login.

    Each exact origin has a distinct ephemeral supervised channel key; an
    enrolled channel alone does not authenticate an owner.
    """

    context: UUID = field(repr=False)
    peers: Mapping[str, str] = field(repr=False)


@dataclass(frozen=True)
class Authority:
    """Private live proof, including independent non-ABA generations."""

    producer: ProducerProof = field(repr=False)
    ledger: LedgerProof = field(repr=False)
    account_epoch: int
    pilot_epoch: int
    session_epoch: int


@dataclass(frozen=True)
class LoginProof:
    owner: UUID = field(repr=False)
    account_epoch: int
    session_epoch: int


@dataclass(frozen=True)
class Resource:
    mime: str
    data: bytes = field(repr=False)


@dataclass(frozen=True)
class Child:
    endpoint: Endpoint
    binding: PreviewBinding = field(repr=False)
    resources: Mapping[str, Resource] = field(repr=False)


@dataclass
class _Session:
    owner: UUID = field(repr=False)
    account_epoch: int
    session_epoch: int
    csrf: str = field(repr=False)
    end: float


@dataclass
class _Lease:
    proof: Authority = field(repr=False)
    end: float


class LocalPreviewBroker:
    """Immutable two-child local pilot configuration and revocable sessions.

    The caller owns every listener, ephemeral certificate and authority
    transport. Readers run bounded/non-reentrant on the trusted side; on
    failed authority IPC grant no further resources. A resource served before
    a concurrent revocation cannot be taken back by this service.
    """

    def __init__(
        self,
        *,
        portal: Endpoint,
        children: Mapping[str, Child],
        enrollment: EnrolledContext,
        verify_login: Callable[[str, str, UUID], LoginProof | None],
        read_private: Callable[[PreviewBinding, UUID], Authority | None],
        clock: Callable[[], float] = monotonic,
    ):
        if set(children) != {"a", "b"} or set(enrollment.peers) != _REQUIRED:
            raise PilotUnavailable("invalid_local_preview_shape")
        if type(enrollment.context) is not UUID or not enrollment.context.int:
            raise PilotUnavailable("invalid_supervised_context")
        peers = dict(enrollment.peers)
        if len(set(peers.values())) != 3 or not all(
            type(value) is str and _HEX.fullmatch(value) for value in peers.values()
        ):
            raise PilotUnavailable("invalid_enrollment")
        self.portal = portal
        endpoints = [portal, *(child.endpoint for child in children.values())]
        if len({endpoint.host for endpoint in endpoints}) != 3 or len({
            endpoint.leaf_sha256 for endpoint in endpoints
        }) != 3:
            raise PilotUnavailable("origin_isolation_required")
        self.children = {}
        for name, child in children.items():
            assets = dict(child.resources)
            if "/" not in assets or len(assets) > 32 or any(
                not _SAFE_PATH.fullmatch(path) or ".." in path
                or type(item) is not Resource or item.mime not in _KINDS
                or type(item.data) is not bytes or not 0 < len(item.data) <= _MAX_RESOURCE
                for path, item in assets.items()
            ):
                raise PilotUnavailable("invalid_preview_resources")
            self.children[name] = Child(child.endpoint, child.binding, MappingProxyType(assets))
        sites = [child.binding.site for child in self.children.values()]
        if len(set(sites)) != 2 or len({child.binding.attempt for child in self.children.values()}) != 2:
            raise PilotUnavailable("isolated_attempts_required")
        self.enrollment = EnrolledContext(enrollment.context, MappingProxyType(peers))
        self._verify_login = verify_login
        self._read_private = read_private
        self._clock = clock
        self._last = -1.0
        self._guard = RLock()
        self._session = None
        self._leases = {}
        self._retired = set()
        self._closed = False
        self._login_budget = 4
        self._challenge = secrets.token_urlsafe(32)

    def _now(self):
        now = self._clock()
        if type(now) not in (int, float) or not isfinite(now) or now < self._last:
            self.close()
            raise PilotUnavailable("local_authority_unavailable")
        self._last = now
        return now

    def endpoint(self, name):
        return self.portal if name == "portal" else self.children[name].endpoint

    def known_peer(self, name, peer):
        match = self.enrollment.peers.get(name)
        return bool(match and type(peer) is str and compare_digest(peer, match))

    def close(self):
        with self._guard:
            self._closed = True
            self._session = None
            self._leases.clear()
            self._challenge = ""

    def _private(self, name):
        child = self.children[name]
        try:
            proof = self._read_private(child.binding, self.enrollment.context)
        except Exception:
            self.close()
            raise PilotUnavailable("local_authority_unavailable") from None
        if proof is None:
            self._retired.add(name)
            self._leases.pop(name, None)
            return None
        if (
            type(proof) is not Authority
            or type(proof.producer) is not ProducerProof
            or type(proof.ledger) is not LedgerProof
            or proof.producer.binding != child.binding
            or proof.ledger.binding != child.binding
            or proof.producer.tls_port != child.endpoint.port
            or proof.producer.certificate_sha256 != child.endpoint.leaf_sha256
            or any(type(epoch) is not int or not 1 <= epoch < 2**63 for epoch in (
                proof.account_epoch, proof.pilot_epoch, proof.session_epoch
            ))
        ):
            self._retired.add(name)
            self._leases.pop(name, None)
            return None
        return proof

    def portal_form(self, peer):
        with self._guard:
            if self._closed:
                raise PilotUnavailable("local_authority_unavailable")
            if not self.known_peer("portal", peer):
                return None
            session = self._session
            if session is not None and self._now() < session.end:
                value = escape(session.csrf, quote=True)
                return (
                    '<h1>Local preview service</h1>'
                    '<form method="post" action="/open/a">'
                    f'<input type="hidden" name="csrf" value="{value}">'
                    '<button>Open preview A</button></form><form method="post" action="/open/b">'
                    f'<input type="hidden" name="csrf" value="{value}">'
                    '<button>Open preview B</button></form>'
                )
            if session is not None:
                # Expiry ends this supervised instance; no fresh proof may revive its leases.
                self.close()
                raise PilotUnavailable("local_authority_unavailable")
            value = escape(self._challenge, quote=True)
            return (
                '<h1>Local preview sign-in</h1><form method="post" action="/signin">'
                f'<input type="hidden" name="csrf" value="{value}">'
                '<label>Owner <input name="owner" autocomplete="username"></label>'
                '<label>Password <input name="password" type="password" autocomplete="current-password"></label>'
                '<button>Sign in</button></form>'
            )

    def sign_in(self, peer, fields):
        with self._guard:
            if self._closed:
                raise PilotUnavailable("local_authority_unavailable")
            if not self.known_peer("portal", peer) or self._session is not None or not self._login_budget:
                return False
            supplied = fields.get("csrf", "")
            if set(fields) != {"owner", "password", "csrf"} or not _CONTEXT_KEY.fullmatch(supplied):
                return False
            if not compare_digest(supplied, self._challenge):
                return False
            self._login_budget -= 1
            try:
                proof = self._verify_login(fields["owner"], fields["password"], self.enrollment.context)
            except Exception:
                self.close()
                raise PilotUnavailable("local_authority_unavailable") from None
            if (
                type(proof) is not LoginProof
                or type(proof.owner) is not UUID or not proof.owner.int
                or any(type(n) is not int or not 1 <= n < 2**63
                       for n in (proof.account_epoch, proof.session_epoch))
            ):
                return False
            self._challenge = ""
            self._session = _Session(proof.owner, proof.account_epoch, proof.session_epoch,
                                     secrets.token_urlsafe(32), self._now() + _MAX_SESSION)
            return True

    def _eligible(self, name, proof, session):
        return (
            proof is not None
            and proof.producer.binding.owner == session.owner
            and proof.account_epoch == session.account_epoch
            and proof.session_epoch == session.session_epoch
            and proof.producer.ready is True and proof.ledger.opted_in is True
            and proof.ledger.active_owner is True and proof.ledger.generated is True
            and type(proof.ledger.owner_authority_epoch) is int
            and 1 <= proof.ledger.owner_authority_epoch < 2**63
            and all(type(end) in (int, float) and isfinite(end) and end > self._now()
                    for end in (proof.producer.expires_at, proof.ledger.expires_at, session.end))
            and name not in self._retired
        )

    def open_preview(self, name, peer, fields):
        with self._guard:
            if self._closed:
                raise PilotUnavailable("local_authority_unavailable")
            session = self._session
            if (
                not self.known_peer("portal", peer)
                or session is None or self._now() >= session.end
                or set(fields) != {"csrf"} or not _CONTEXT_KEY.fullmatch(fields["csrf"])
                or not compare_digest(session.csrf, fields["csrf"])
                or name in self._leases or name in self._retired
            ):
                return None
            first = self._private(name)
            if not self._eligible(name, first, session):
                return None
            # Existing admission checks exact attempt/child/revision/profile/launch/lease
            # and single-use identity. The grant never leaves the broker.
            guard = PreviewAdmission(
                portal_port=self.portal.port,
                read_private_producer=lambda _: self._producer(name, first),
                read_ledger=lambda _: self._ledger(name, first),
                clock=self._now,
            )
            try:
                binding = self.children[name].binding
                audience = BrowserAudience(binding.site, session.owner, self.enrollment.context)
                guard.register_from_private_state(binding)
                pending = guard.issue(audience)
                guard.redeem(pending.token, audience)
                final = self._private(name)
                if final != first or not self._eligible(name, final, session):
                    raise PreviewAdmissionDenied()
            except PreviewAdmissionDenied:
                self._retired.add(name)
                if self._closed:
                    raise PilotUnavailable("local_authority_unavailable") from None
                return None
            end = min(session.end, final.producer.expires_at, final.ledger.expires_at)
            self._leases[name] = _Lease(final, end)
            return self.endpoint(name).origin + "/"

    def _producer(self, name, original):
        proof = self._private(name)
        return proof.producer if proof == original else None

    def _ledger(self, name, original):
        proof = self._private(name)
        return proof.ledger if proof == original else None

    def resource(self, name, peer, path):
        with self._guard:
            if self._closed:
                raise PilotUnavailable("local_authority_unavailable")
            session, lease = self._session, self._leases.get(name)
            if (
                not self.known_peer(name, peer)
                or session is None or lease is None
                or self._now() >= lease.end
            ):
                return None
            proof = self._private(name)
            # Take no cache shortcut—not even for subresources or re-used TLS connections.
            if proof != lease.proof or not self._eligible(name, proof, session):
                self._retired.add(name)
                self._leases.pop(name, None)
                return None
            asset = self.children[name].resources.get(path)
            if asset is None:
                return None
            final = self._private(name)
            if final != lease.proof or not self._eligible(name, final, session):
                self._retired.add(name)
                self._leases.pop(name, None)
                return None
            return asset


class BrowserRequestProofs:
    """One-use HTTP request proof from a trusted native BrowserContext driver.

    Exact paths/methods, independent per-origin keys, short-lived nonce/cache,
    and private native enrollment. No renderer, browser storage, URL, cookie
    or upstream receives the key. A forged page header is never an authority.
    """

    HEADER = "X-Base2-Local-Context"
    WINDOW = 4.0
    CAPACITY = 256
    _RESOURCES = frozenset({"/", "/app.js", "/api/status"})
    _PORTAL_POST = frozenset({"/signin", "/open/a", "/open/b"})

    def __init__(self, enrollment: EnrolledContext, keys: Mapping[str, bytes], wall_clock=time):
        if set(keys) != _REQUIRED or any(
            type(key) is not bytes or len(key) != 32
            or sha256(key).hexdigest() != enrollment.peers.get(name)
            for name, key in keys.items()
        ):
            raise PilotUnavailable("invalid_supervised_context")
        self._ids = dict(enrollment.peers)
        self._keys = dict(keys)
        self._clock = wall_clock
        self._last = 0.0
        self._seen = {name: {} for name in keys}
        self._guard = RLock()

    def verify(self, name, method, path, raw_body, supplied):
        if (
            name not in self._keys
            or type(raw_body) is not bytes or len(raw_body) > _MAX_BODY
            or not supplied or len(supplied) != 1
            or not re.fullmatch(r"[0-9]{13}:[a-f0-9]{32}:[a-f0-9]{64}", supplied[0])
            or (name=="portal" and not ((method in {"GET","HEAD"} and path=="/" and not raw_body)
                                     or (method=="POST" and path in self._PORTAL_POST and raw_body)))
            or (name!="portal" and (method not in {"GET","HEAD"} or path not in self._RESOURCES or raw_body))
        ):
            return None
        timestamp, nonce, received = supplied[0].split(":")
        signed = "\n".join((name,method,path,timestamp,nonce,sha256(raw_body).hexdigest())).encode()
        expected = hmac_digest(self._keys[name], signed, "sha256").hex()
        if not compare_digest(expected, received):
            return None
        with self._guard:
            now = self._clock()
            if type(now) not in (float, int) or not isfinite(now) or now < self._last:
                return None
            self._last = now
            stamp = int(timestamp)/1000
            if not now-self.WINDOW <= stamp <= now+0.5:
                return None
            seen = self._seen[name]
            for key in tuple(seen):
                if seen[key] < now:
                    del seen[key]
            if nonce in seen or len(seen) >= self.CAPACITY:
                return None
            seen[nonce] = stamp+self.WINDOW
            return self._ids[name]


class _LocalServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False
    request_queue_size = 8

    def __init__(self, endpoint, handler, tls):
        if not isinstance(tls, ssl.SSLContext):
            raise PilotUnavailable("local_tls_required")
        if tls.minimum_version < ssl.TLSVersion.TLSv1_2:
            raise PilotUnavailable("local_tls_required")
        self._tls = tls
        self._capacity = BoundedSemaphore(8)
        super().__init__((endpoint.host, endpoint.port), handler)

    def get_request(self):
        raw, address = super().get_request()
        try:
            raw.settimeout(2.5)
            return self._tls.wrap_socket(raw, server_side=True, do_handshake_on_connect=False), address
        except Exception:
            raw.close()
            raise

    def process_request(self, request, address):
        if not self._capacity.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, address)
        except Exception:
            self._capacity.release()
            raise

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self._capacity.release()

    def handle_error(self, request, client_address):
        # SSL negotiation, malformed HTTP and disconnects never reveal input.
        pass


def serve_local_endpoint(
    broker: LocalPreviewBroker, name: str, *, certificate: Path, key: Path, proofs: BrowserRequestProofs
):
    """Bind only a fixed literal loopback endpoint and verified local leaf.

    Paths belong to the private trusted supervisor—not browser/user input.
    """
    if name not in _REQUIRED:
        raise PilotUnavailable("unknown_local_service")
    endpoint = broker.endpoint(name)
    presented = ssl.PEM_cert_to_DER_cert(certificate.read_text(encoding="ascii"))
    if not compare_digest(sha256(presented).hexdigest(), endpoint.leaf_sha256):
        raise PilotUnavailable("preview_leaf_mismatch")
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.minimum_version = ssl.TLSVersion.TLSv1_2
    tls.load_cert_chain(certificate, key)

    class Handler(BaseHTTPRequestHandler):
        server_version = "Base2LocalPreview"
        sys_version = ""
        protocol_version = "HTTP/1.0"

        def log_message(self, *args):
            pass

        def send_error(self, code, message=None, explain=None):
            self.reply(404, b"Preview unavailable")

        def reply(self, code, payload=b"", mime="text/plain"):
            self.close_connection = True
            self.send_response(code)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            # Keep same-origin form POST Origin intact; cross-origin handoff still
            # never discloses a referrer and every child resource uses no-referrer.
            self.send_header("Referrer-Policy", "same-origin" if name == "portal" else "no-referrer")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Cross-Origin-Opener-Policy", "same-origin")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            policy = "default-src 'none'; base-uri 'none'; frame-ancestors 'none';"
            if name == "portal":
                policy += " form-action 'self'"
            else:
                policy += " form-action 'none'; script-src 'self'; style-src 'self'; connect-src 'self'"
            self.send_header("Content-Security-Policy", policy)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(payload)

        def peer(self, body=b""):
            if (
                not ip_address(self.client_address[0]).is_loopback
                or self.headers.get_all("Host") != [endpoint.authority]
                or any(key.lower() == "forwarded" or key.lower().startswith("x-forwarded-")
                       for key in self.headers)
            ):
                return None
            return proofs.verify(name, self.command, self.path, body, self.headers.get_all(proofs.HEADER))

        def fields(self):
            if (
                self.headers.get_all("Origin") != [endpoint.origin]
                or self.headers.get_all("Content-Type") != ["application/x-www-form-urlencoded"]
                or self.headers.get_all("Transfer-Encoding")
            ):
                return None
            lengths = self.headers.get_all("Content-Length")
            if not lengths or len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,3}", lengths[0]):
                return None
            size = int(lengths[0])
            if not 0 < size <= _MAX_BODY:
                return None
            try:
                raw = self.rfile.read(size)
                if len(raw) != size:
                    return None
                parsed = parse_qs(raw.decode("ascii"), max_num_fields=3, strict_parsing=True,
                                  keep_blank_values=True, encoding="utf-8", errors="strict")
                if any(len(values) != 1 for values in parsed.values()):
                    return None
                return ({key: values[0] for key, values in parsed.items()}, raw)
            except (UnicodeError, ValueError, TimeoutError):
                return None

        def do_GET(self):
            try:
                if self.headers.get_all("Transfer-Encoding") or self.headers.get_all("Content-Length") not in (None, ["0"]):
                    return self.reply(404, b"Preview unavailable")
                peer = self.peer()
                if name == "portal":
                    if self.path != "/":
                        return self.reply(404, b"Preview unavailable")
                    form = broker.portal_form(peer)
                    if form is None:
                        return self.reply(404, b"Preview unavailable")
                    prefix = '<!doctype html><html lang="en"><title>Local preview</title><main>'
                    return self.reply(200, (prefix + form + "</main></html>").encode(), "text/html")
                found = broker.resource(name, peer, self.path)
                if found is None:
                    return self.reply(404, b"Preview unavailable")
                return self.reply(200, found.data, found.mime)
            except PilotUnavailable:
                return self.reply(503, b"Preview unavailable")

        do_HEAD = do_GET

        def do_POST(self):
            try:
                if name != "portal":
                    return self.reply(404, b"Preview unavailable")
                parsed = self.fields()
                if parsed is None:
                    return self.reply(404, b"Preview unavailable")
                fields, body = parsed
                peer = self.peer(body)
                if peer is None:
                    return self.reply(404, b"Preview unavailable")
                prefix = '<!doctype html><html lang="en"><title>Local preview</title><main>'
                if self.path == "/signin" and broker.sign_in(peer, fields):
                    form = broker.portal_form(peer)
                    return self.reply(200, (prefix + form + "</main></html>").encode(), "text/html")
                if self.path in {"/open/a", "/open/b"}:
                    location = broker.open_preview(self.path[-1], peer, fields)
                    if location:
                        # A new user navigation, never a redirect with inherited request proof.
                        # The href is a fixed trusted local origin and carries no credential.
                        link = '<a rel="noreferrer" href="' + escape(location, quote=True) + '">Continue to preview</a>'
                        return self.reply(200, (prefix + link + "</main></html>").encode(), "text/html")
                return self.reply(404, b"Preview unavailable")
            except PilotUnavailable:
                return self.reply(503, b"Preview unavailable")

    return _LocalServer(endpoint, Handler, tls)
