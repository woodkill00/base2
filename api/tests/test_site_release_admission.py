from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

from fastapi import HTTPException
import pytest

from api.repositories.lifecycle_release import EVIDENCE, PUBLISH
from api.security import site_release_admission as app


def test_native_adapter_never_attests_evidence_and_requires_role_from_same_scope():
    cursor = MagicMock()
    actor = uuid4()
    assert not app.authorize_transactional_actor(cursor, "site-test", actor, EVIDENCE)
    cursor.execute.assert_not_called()
    for value, expected in [(None, False), (("viewer",), False), (("owner",), True)]:
        cursor.fetchone.return_value = value
        assert app.authorize_transactional_actor(cursor, "site-test", actor, PUBLISH) is expected
        assert cursor.execute.call_args.args[1] == (str(actor), "site-test")


def test_owner_pilot_release_admission_requires_current_auth_and_cookie_csrf(monkeypatch):
    actor = uuid4()
    principal = SimpleNamespace(user_id=actor, recently_authenticated=False, authenticated_at=datetime.now(UTC))
    monkeypatch.setattr(app, "require_current_owner_pilot", lambda request: None)
    monkeypatch.setattr(app, "require_tenant", lambda request: "site-test")
    monkeypatch.setattr(app, "require_authenticated_principal", lambda request: principal)
    monkeypatch.setattr(app, "require_permission", lambda **kw: True)
    monkeypatch.setattr(app.settings, "SESSION_COOKIE_NAME", "owner_session")
    monkeypatch.setattr(app.settings, "CSRF_COOKIE_NAME", "owner_csrf")
    req = SimpleNamespace(cookies={"owner_session": "test", "owner_csrf": "value"}, headers={})
    assert app.admit(req, permission=PUBLISH, mutation=False).actor == actor
    with pytest.raises(HTTPException, match="recent_reauthentication"):
        app.admit(req, permission=PUBLISH, mutation=True)
    principal.recently_authenticated = True
    with pytest.raises(HTTPException, match="site_release_not_found"):
        app.admit(req, permission=PUBLISH, mutation=True)
    req.headers["X-CSRF-Token"] = "value"
    assert app.admit(req, permission=PUBLISH, mutation=True).site_id == "site-test"
