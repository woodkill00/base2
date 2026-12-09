"""Review-only native fixture helper. No router or listener mount, and no product edits."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from time import monotonic
from uuid import UUID

# This fixture deliberately calls the canonical endpoints, not login_user,
# which can return a provisional credential before an active MFA check.
from fastapi import HTTPException, Request, Response
from api.auth import repo
from api.auth.tokens import decode_access_token, hash_token
from api.repositories.identity_admin import require_permission
from api.routes.auth import _LoginRequest, _MfaLoginRequest, auth_login, auth_login_mfa
from api.security.identity import require_recent_reauthentication
from api.settings import settings


@dataclass(frozen=True, repr=False)
class FixtureWitness:
    owner: UUID
    # An internal object, never taken from ASGI/browser headers or serialized.
    context: object
    issued_until: float


async def authenticate_for_fixture(
    *,
    expected_context: object,
    verified_context: object,
    trusted_scope: dict,
    site: str,
    email: str,
    password: str,
    totp: str | None,
    diagnostic=lambda stage: None,
) -> FixtureWitness | None:
    """No independent transport assertion; called only after verified local TLS."""
    if verified_context is None or verified_context is not expected_context:
        return None
    client = trusted_scope.get("client")
    if (trusted_scope.get("scheme") != "https" or not client or client[0] != "127.0.0.1"
            or settings.ENV != "test" or settings.AUTH_REFRESH_COOKIE):
        return None
    # Do not admit browser Authorization, Cookie, X-Forwarded-* or tenant claims
    # into this internal call. Real caller has independently authenticated
    # expected_context; the Request shape is needed only by canonical code.
    request = Request({**trusted_scope, "headers": []})
    disposable = Response()
    result = None
    passed_mfa = False
    stage = "password_attempted"
    try:
        result = await auth_login(request, disposable, _LoginRequest(email=email, password=password))
        if result.get("mfa_required") is True:
            diagnostic("canonical_mfa_required")
            challenge = result.pop("challenge_token", None)
            if not isinstance(challenge, str):
                diagnostic("canonical_contract_mismatch")
                return None
            if not isinstance(totp, str):
                diagnostic("canonical_mfa_omitted")
                return None
            disposable = Response()
            stage = "mfa_attempted"
            result = await auth_login_mfa(
                request, disposable, _MfaLoginRequest(challenge_token=challenge, code=totp),
            )
            passed_mfa = True
            diagnostic("canonical_mfa_completed")
            stage = "post_mfa"
        # Fixture sets AUTH_REFRESH_COOKIE=false privately so no refresh token
        # is forwarded; immediately retire known provisional/final artifacts.
        issued = result.pop("refresh_token", None)
        access = result.pop("access_token", None)
        if not isinstance(issued, str) or not isinstance(access, str):
            return None
        token_hash = hash_token(issued)
        record = repo.find_refresh_token(token_hash=token_hash)
        if record is None:
            return None
        repo.revoke_refresh_token(token_id=record["id"])
        retired = repo.find_refresh_token(token_hash=token_hash)
        if retired is None or retired["id"] != record["id"] or retired["revoked_at"] is None:
            return None
        # Mandatory for this particular qualification: a misconfigured seed
        # must never let a valid password look like a completed MFA test.
        diagnostic("canonical_refresh_retired")
        if not passed_mfa:
            diagnostic("canonical_mfa_branch_missing")
            return None
        claim = decode_access_token(access)
        owner = UUID(str(claim["sub"]))
        if str(record["user_id"]) != str(owner):
            return None
        if claim.get("reauth") is not True:
            return None
        require_recent_reauthentication(
            authenticated_at=datetime.fromtimestamp(claim["iat"], tz=timezone.utc),
        )
        principal = repo.get_user_by_id(owner)
        if principal is None or not principal.is_active or not principal.is_email_verified:
            return None
        member = require_permission(user_id=owner, tenant_id=site, permission="operations.manage")
        if member["role"] != "owner":
            diagnostic("canonical_wrong_owner_role")
            return None
        diagnostic("canonical_owner_confirmed")
        return FixtureWitness(owner=owner, context=expected_context, issued_until=monotonic() + 5.0)
    except HTTPException as exc:
        diagnostic("canonical_mfa_code_denied" if stage == "mfa_attempted" and exc.status_code == 401
                   else "canonical_unexpected_http")
        return None
    except Exception:
        diagnostic("canonical_unexpected_internal")
        # Synthetic harness may log stable stage names only; never stringify
        # canonical errors, headers, body, password, factor, token or session.
        return None
    finally:
        if isinstance(result, dict):
            result.clear()
