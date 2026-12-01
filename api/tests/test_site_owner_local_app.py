from fastapi.testclient import TestClient

from api.site_owner_local_app import create_app


def test_explicit_loopback_service_never_admits_other_hosts_or_oversized_payloads():
    app = create_app(pilot_site="pilot-site", source_commit="a" * 40)
    client = TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 39000))
    url = "/site-owner/v1/pilot-site/wizard/attempts"
    assert client.get("/openapi.json").status_code == 404
    assert client.post(url, content=b"", headers={"Content-Type": "text/plain"}).status_code == 415
    assert client.post(url, json={"text": "x" * 4096}).status_code == 413
    assert client.post(url, json={}, headers={"Host": "preview.example"}).status_code == 400
    malformed = client.post(url, json={})
    assert malformed.status_code == 422 and malformed.headers["Cache-Control"] == "no-store"


def test_local_service_forwards_valid_bounded_json_to_router(monkeypatch):
    from datetime import UTC, datetime
    from uuid import uuid4

    from api.routes import site_wizard
    from api.security.request_auth import PublicPrincipal

    actor = uuid4()
    monkeypatch.setattr(site_wizard, "require_authenticated_principal",
                        lambda req: PublicPrincipal(actor, datetime.now(UTC), True))
    monkeypatch.setattr(site_wizard, "require_permission", lambda **kw: True)
    monkeypatch.setattr(site_wizard.site_wizard, "create_attempt",
                        lambda intent: ({"status": "queued"}, False))
    client = TestClient(create_app(pilot_site="pilot-site", source_commit="a"*40),
                        base_url="http://127.0.0.1", client=("127.0.0.1", 39000))
    outcome = client.post("/site-owner/v1/pilot-site/wizard/attempts",
                          headers={"X-Tenant-Id": "pilot-site"}, json={
                              "requestId": str(uuid4()), "name": "Test Studio",
                              "description": "Description of the Test Studio.",
                              "theme": "obsidian", "modules": ["forms", "gallery"],
                          })
    assert outcome.status_code == 201, outcome.text
