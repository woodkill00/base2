"""Unmounted, in-process admission for one trusted local Wizard preview lease.

No routing, file access, environment parsing, network client, or worker hook lives
here. Both readers must be private host/ledger adapters, never browser inputs.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from hashlib import sha256
from hmac import compare_digest
from math import isfinite
import re
import secrets
from threading import Lock
from time import monotonic
from uuid import UUID

_HEX40 = re.compile(r'[a-f0-9]{40}')
_SHA256 = re.compile(r'[a-f0-9]{64}')
_SITE = re.compile(r'[a-z][a-z0-9-]{2,62}')
_TOKEN = re.compile(r'[A-Za-z0-9_-]{43}')
_GENERATED_REVISION = 3
_MAX_LEASE_SECONDS = 3600
MAX_GRANT_SECONDS = 30


class PreviewAdmissionDenied(ValueError):
    """Only stable, non-identifying denial for every failed proof."""

    def __init__(self) -> None:
        super().__init__('wizard_preview_unavailable')


def _matches(pattern: re.Pattern, value: object) -> bool:
    return type(value) is str and pattern.fullmatch(value) is not None


def _present_id(value: object) -> bool:
    return type(value) is UUID and value.int != 0


def _timely(value: object) -> bool:
    return type(value) in (int, float) and 0 <= value < 2**53 and isfinite(value)


@dataclass(frozen=True)
class PreviewBinding:
    site: str
    owner: UUID
    attempt: UUID
    source_commit: str
    source_tree: str
    profile: str
    child: str
    project: str
    ledger_revision: int
    launch_generation: int
    lease: UUID


@dataclass(frozen=True)
class ProducerProof:
    """Value obtained by the private adapter after ownership and edge TLS proof.

    The listener contract is literal IPv4 loopback over HTTPS, with no host or
    path parameter. These fields never become part of a browser-facing result.
    """

    binding: PreviewBinding = field(repr=False)
    tls_port: int = field(repr=False)
    certificate_sha256: str = field(repr=False)
    expires_at: float
    ready: bool


@dataclass(frozen=True)
class LedgerProof:
    binding: PreviewBinding = field(repr=False)
    expires_at: float
    opted_in: bool
    active_owner: bool
    owner_authority_epoch: int
    generated: bool


@dataclass(frozen=True)
class BrowserAudience:
    """Only a future trusted transport may attest this per-context identifier."""

    site: str = field(repr=False)
    owner: UUID = field(repr=False)
    context: UUID = field(repr=False)


@dataclass(frozen=True)
class NavigationGrant:
    token: str = field(repr=False)
    expires_at: float


@dataclass(frozen=True)
class LaunchAdmission:
    """In-process authorization only; no preview endpoint or HTML is returned."""

    binding: PreviewBinding = field(repr=False)
    audience: BrowserAudience = field(repr=False)
    expires_at: float


@dataclass(frozen=True)
class _Pending:
    digest: bytes = field(repr=False)
    audience: BrowserAudience = field(repr=False)
    expires_at: float


class PreviewAdmission:
    """One registered launch, at most one pending 30-second grant at a time.

    Calls to the local proof readers must be bounded and non-reentrant. The
    lock serializes in-process use/stop and prevents duplicate redemption; it
    cannot make a DB revocation atomic with a future browser navigation.
    """

    def __init__(
        self,
        *,
        portal_port: int,
        read_private_producer: Callable[[PreviewBinding], ProducerProof | None],
        read_ledger: Callable[[PreviewBinding], LedgerProof | None],
        clock: Callable[[], float] = monotonic,
    ) -> None:
        if type(portal_port) is not int or not 1024 <= portal_port <= 65535:
            raise PreviewAdmissionDenied()
        self._portal_port = portal_port
        self._read_producer = read_private_producer
        self._read_ledger = read_ledger
        self._clock = clock
        self._guard = Lock()
        self._registered: ProducerProof | None = None
        self._pending: _Pending | None = None
        self._authority_epoch: int | None = None
        self._last_check: float | None = None
        self._closed = False

    @staticmethod
    def _exact_binding(binding: PreviewBinding) -> bool:
        return (
            type(binding) is PreviewBinding
            and _matches(_SITE, binding.site)
            and _present_id(binding.owner)
            and _present_id(binding.attempt)
            and _matches(_HEX40, binding.source_commit)
            and _matches(_HEX40, binding.source_tree)
            and _matches(_SITE, binding.profile)
            and type(binding.child) is str
            and binding.child == f'base2-child-{binding.profile}'
            and type(binding.project) is str
            and binding.project == f'base2w-{binding.attempt.hex}'
            and type(binding.ledger_revision) is int
            and binding.ledger_revision == _GENERATED_REVISION
            and type(binding.launch_generation) is int
            and 1 <= binding.launch_generation < 2**63
            and _present_id(binding.lease)
        )

    @staticmethod
    def _attested_for(audience: BrowserAudience, binding: PreviewBinding) -> bool:
        return (
            type(audience) is BrowserAudience
            and _matches(_SITE, audience.site)
            and audience.site == binding.site
            and _present_id(audience.owner)
            and audience.owner == binding.owner
            and _present_id(audience.context)
        )

    def _close(self) -> None:
        self._closed = True
        self._registered = self._pending = None
        self._authority_epoch = None

    def stop(self) -> None:
        """Permanently retire this launch; new worker generation gets a new instance."""
        with self._guard:
            self._close()

    def _now(self) -> float:
        now = self._clock()
        if not _timely(now) or (self._last_check is not None and now < self._last_check):
            raise PreviewAdmissionDenied()
        self._last_check = now
        return now

    def _state(self, binding: PreviewBinding) -> tuple[ProducerProof, float, float, int]:
        try:
            producer = self._read_producer(binding)
            ledger = self._read_ledger(binding)
            now = self._now()
            if (
                type(producer) is not ProducerProof
                or not self._exact_binding(producer.binding)
                or producer.binding != binding
                or producer.ready is not True
                or type(producer.tls_port) is not int
                or not 1024 <= producer.tls_port <= 65535
                or producer.tls_port == self._portal_port
                or not _matches(_SHA256, producer.certificate_sha256)
                or not _timely(producer.expires_at)
                or not now < producer.expires_at <= now + _MAX_LEASE_SECONDS
                or type(ledger) is not LedgerProof
                or not self._exact_binding(ledger.binding)
                or ledger.binding != binding
                or ledger.opted_in is not True
                or ledger.active_owner is not True
                or type(ledger.owner_authority_epoch) is not int
                or not 1 <= ledger.owner_authority_epoch < 2**63
                or (
                    self._authority_epoch is not None
                    and ledger.owner_authority_epoch != self._authority_epoch
                )
                or ledger.generated is not True
                or not _timely(ledger.expires_at)
                or ledger.expires_at <= now
                or (self._registered is not None and producer != self._registered)
            ):
                raise PreviewAdmissionDenied()
            limit = min(producer.expires_at, ledger.expires_at)
            return producer, now, limit, ledger.owner_authority_epoch
        except Exception:
            # Never reuse stale proof after a failure or disclose internal errors.
            self._close()
            raise PreviewAdmissionDenied() from None

    def register_from_private_state(self, binding: PreviewBinding) -> None:
        with self._guard:
            if self._closed or self._registered is not None or not self._exact_binding(binding):
                raise PreviewAdmissionDenied()
            self._registered, _, _, self._authority_epoch = self._state(binding)

    def issue(self, audience: BrowserAudience) -> NavigationGrant:
        with self._guard:
            producer = self._registered
            if producer is None or not self._attested_for(audience, producer.binding):
                raise PreviewAdmissionDenied()
            _, now, limit, _ = self._state(producer.binding)
            if self._pending is not None and self._pending.expires_at > now:
                raise PreviewAdmissionDenied()
            token = secrets.token_urlsafe(32)
            expires_at = min(now + MAX_GRANT_SECONDS, limit)
            self._pending = _Pending(sha256(token.encode('ascii')).digest(), audience, expires_at)
            return NavigationGrant(token, expires_at)

    def redeem(self, grant: str, audience: BrowserAudience) -> LaunchAdmission:
        with self._guard:
            producer, pending = self._registered, self._pending
            if (
                producer is None
                or pending is None
                or not self._attested_for(audience, producer.binding)
                or audience != pending.audience
                or not _matches(_TOKEN, grant)
                or not compare_digest(sha256(grant.encode('ascii')).digest(), pending.digest)
            ):
                raise PreviewAdmissionDenied()
            # Consume before the final private check. An invalid/revoked attempt
            # cannot retry against a changing backend state or replay in a tab.
            self._pending = None
            _, now, limit, _ = self._state(producer.binding)
            if now >= pending.expires_at:
                raise PreviewAdmissionDenied()
            return LaunchAdmission(producer.binding, audience, min(pending.expires_at, limit))
