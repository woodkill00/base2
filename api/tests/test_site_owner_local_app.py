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


def test_portal_is_explicit_local_and_serves_only_allowlisted_assets(tmp_path):
    import pytest

    def client(app, peer="127.0.0.1"):
        return TestClient(app, base_url="http://127.0.0.1:58426", client=(peer, 39000))

    base = {"pilot_site": "pilot-site", "source_commit": "a" * 40}
    assert client(create_app(**base)).get("/").status_code == 404
    with pytest.raises(ValueError, match="wizard_portal_not_built"):
        create_app(**base, portal=tmp_path)
    for file in ("index.html", "wizard.js", "wizard.css", "not-served.txt"):
        (tmp_path / file).write_text("fixture")
    app = create_app(**base, portal=tmp_path)
    local = client(app)
    response = local.get("/")
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    assert "frame-ancestors 'none'" in response.headers["Content-Security-Policy"]
    assert local.get("/wizard.js").status_code == 200 and local.get("/wizard.css").status_code == 200
    assert local.get("/wizard-config.json").json() == {"siteId": "pilot-site"}
    assert local.get("/not-served.txt").status_code == 404
    assert client(app, "192.0.2.12").get("/").status_code == 404
    endpoint = "/site-owner/v1/pilot-site/wizard/attempts"
    assert local.post(endpoint, json={}, headers={"Origin": "http://127.0.0.1:9000"}).status_code == 403
    assert local.post(endpoint, json={}, headers={"Sec-Fetch-Site": "same-site"}).status_code == 403
    assert local.post(endpoint, json={}, headers={"Origin": "http://127.0.0.1:58426"}).status_code == 422
