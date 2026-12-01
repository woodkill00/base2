from importlib import import_module

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from api.security.site_owner_pilot import is_owner_pilot_site, require_current_owner_pilot


def test_admission_requires_development_and_one_exact_configured_profile(monkeypatch):
    monkeypatch.delenv("BASE2_SITE_OWNER_PILOT_SITE", raising=False)
    assert not is_owner_pilot_site("pilot-site", profile_id="pilot-site")
    monkeypatch.setenv("BASE2_SITE_OWNER_PILOT_SITE", "pilot-site")
    monkeypatch.setenv("ENV", "test")
    assert is_owner_pilot_site("pilot-site", profile_id="pilot-site")
    assert not is_owner_pilot_site("other-site", profile_id="pilot-site")
    assert not is_owner_pilot_site("pilot-site", profile_id="other-site")
    monkeypatch.setenv("ENV", "production")
    assert not is_owner_pilot_site("pilot-site", profile_id="pilot-site")
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("BASE2_SITE_OWNER_PILOT_SITE", "pilot-site,other-site")
    assert not is_owner_pilot_site("pilot-site", profile_id="pilot-site")


def test_router_attachment_still_checks_each_requests_selected_site(monkeypatch):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("BASE2_SITE_OWNER_PILOT_SITE", "pilot-site")
    # Another suite test deliberately invalidates the loaded settings module.
    # Patch the current module, just as require_current_owner_pilot imports it.
    monkeypatch.setattr(import_module("api.settings"), "SITE_MANIFEST", {"siteId": "pilot-site"})
    app = FastAPI()

    @app.get("/owner", dependencies=[Depends(require_current_owner_pilot)])
    def fixture_route():
        return {"ok": True}

    client = TestClient(app)
    assert client.get("/owner", headers={"X-Tenant-Id": "pilot-site"}).status_code == 200
    denial = client.get("/owner", headers={"X-Tenant-Id": "other-site"})
    assert denial.status_code == 404
    assert denial.headers["Cache-Control"] == "no-store"
