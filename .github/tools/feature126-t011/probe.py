"""Disposable Compose T011 backend probe; never imported by an application."""
from contextlib import contextmanager
from dataclasses import replace
from hashlib import sha256
from http.client import HTTPConnection
import os
import sys
from urllib.parse import urlparse

import httpx
import psycopg2
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import socket
from threading import Thread
from time import monotonic, sleep
from uuid import UUID, uuid4

import pytest
import uvicorn
from api.repositories.lifecycle_release import EVIDENCE, SiteReleaseRepository
from api.repositories.lifecycle_release_materialize import PublishedTextCatalog
from api.services.lifecycle_release import ReleaseError
from api.services.lifecycle_release_capture import RELEASE_CHECKS, VerifiedReleaseReport, build_captured_manifest
from api.site_manifest import load_runtime_manifest
from api.site_release_local_app import LocalReleaseConfig, build_local_release_app
from api.tests.test_lifecycle_release_postgres import payload
from api.db import workspace_db_conn
from api.redis_client import get_client, tenant_key

SITE = "journey-reference"
HOST = "journey.example"
LEGACY_HOST = "non-opted.example"
ORIGIN = "127.0.0.1"
MAX_BODY = 512 * 1024
ROUTES = frozenset(("/", "/about", "/old", "/sitemap.xml", "/robots.txt", "/not-published"))
LEGACY_JS = b"/* synthetic immutable legacy fixture */"
FORBIDDEN = frozenset(("forwarded", "x-forwarded-host", "x-forwarded-for", "x-forwarded-proto",
                       "x-forwarded-port", "x-original-host", "x-original-uri", "x-rewrite-url",
                       "x-tenant-id", "transfer-encoding", "content-length"))


@contextmanager
def local_origin(reader, profile_digest):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as reserved:
        reserved.bind((ORIGIN, 0))
        port = reserved.getsockname()[1]
        app = build_local_release_app(config=LocalReleaseConfig(SITE, profile_digest, port, enabled=True),
                                      environment="test", read_state=reader)
        server = uvicorn.Server(uvicorn.Config(app, host=ORIGIN, port=port,
                                               proxy_headers=False, access_log=False))
        thread = Thread(target=server.run, kwargs={"sockets": [reserved]}, daemon=True)
        thread.start()
        try:
            deadline = monotonic() + 8
            while not server.started:
                assert thread.is_alive() and monotonic() < deadline, "origin startup failed"
                sleep(.01)
            yield port
        finally:
            server.should_exit = True
            thread.join(6)
            assert not thread.is_alive(), "origin shutdown failed"


@contextmanager
def local_router(upstream_port):
    observed = []
    cache = {}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def result(self, status, body=b"", headers=(), cache_status="DENY"):
            self.send_response(status)
            for key, value in headers:
                self.send_header(key, value)
            if not any(key.lower() == "cache-control" for key, _ in headers):
                self.send_header("Cache-Control", "no-store")
            self.send_header("X-Lab-Cache", cache_status)
            if not any(key.lower() == "content-length" for key, _ in headers):
                self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def route(self):
            addresses = self.headers.get_all("Host") or []
            if self.client_address[0] != ORIGIN or len(addresses) != 1:
                return self.result(421)
            listen = self.server.server_port
            if self.command not in {"GET", "HEAD"}:
                return self.result(405)
            raw_target = self.raw_requestline.split(b" ")
            if len(raw_target) != 3 or raw_target[1] != self.path.encode("latin-1"):
                return self.result(400)
            if any(name.lower() in FORBIDDEN or name.lower().startswith("x-forwarded-")
                   for name in self.headers.keys()):
                return self.result(421)
            if addresses[0] == f"{LEGACY_HOST}:{listen}":
                if self.path != "/fixed-static.js":
                    return self.result(404)
                hit = self.path in cache
                cache.setdefault(self.path, LEGACY_JS)
                return self.result(200, cache[self.path],
                    (("Cache-Control", "public, max-age=31536000, immutable"),), "HIT" if hit else "MISS")
            if addresses[0] != f"{HOST}:{listen}":
                return self.result(421)
            # Exact known raw pathname, no decoding, prefix, query or host fallback.
            if self.path not in ROUTES:
                return self.result(404)
            condition = self.headers.get_all("If-None-Match") or []
            if len(condition) > 1 or (condition and len(condition[0]) > 200):
                return self.result(400)
            upstream = HTTPConnection(ORIGIN, upstream_port, timeout=4)
            try:
                headers = {"Host": f"{HOST}:{upstream_port}"}
                if condition:
                    headers["If-None-Match"] = condition[0]
                upstream.request(self.command, self.path, headers=headers)
                received = upstream.getresponse()
                body = received.read(MAX_BODY + 1)
                control = received.getheader("Cache-Control", "")
                if len(body) > MAX_BODY or not control.startswith("no-store"):
                    return self.result(502)
                observed.append((self.command, self.path, received.status, sha256(body).hexdigest()))
                allowed = {"cache-control", "etag", "content-type", "content-length", "location", "x-robots-tag"}
                return self.result(received.status, body, tuple(
                    (key, value) for key, value in received.getheaders() if key.lower() in allowed), "BYPASS")
            except OSError:
                return self.result(503)
            finally:
                upstream.close()

        do_GET = do_HEAD = do_POST = route

    with ThreadingHTTPServer((ORIGIN, 0), Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield server.server_port, observed
        finally:
            server.shutdown()
            thread.join(5)
            assert not thread.is_alive(), "router shutdown failed"


def get(port, path, *, host=HOST, method="GET", headers=None):
    client = HTTPConnection(ORIGIN, port, timeout=5)
    try:
        client.request(method, path, headers={"Host":f"{host}:{port}", **(headers or {})})
        response = client.getresponse()
        return response.status, response.read(), {key.lower(): value for key, value in response.getheaders()}
    finally:
        client.close()


FULL_DB = "base2_e2e_t011_integrated"
SELECTED_DIGEST = "7fb77c353b0702ebbf5043cd132f79f678fe215317b3f76e36f2b1653e9c6ee8"


CASES = {"Original synthetic": (101, 1), "Replacement synthetic": (201, 2), "Stale competitor": (301, 2)}
DRAFT = UUID(int=91)
PHASE = "scope"

def phase(name):
    global PHASE
    PHASE = name

def pg():
    assert os.environ["ENV"] == "test" and os.environ["T011_DISPOSABLE_COMPOSE"] == "yes"
    assert os.environ["DB_HOST"] == "postgres" and os.environ["DB_NAME"] == FULL_DB
    assert os.environ["BASE2_EMAIL_ADAPTER"] == "disabled"
    broker = urlparse(os.environ["CELERY_BROKER_URL"])
    assert broker.scheme == "redis" and broker.hostname == "redis" and broker.password
    assert get_client().ping()

    def owner():
        return psycopg2.connect(host="postgres", port=5432, dbname=FULL_DB,
                                user=os.environ["POSTGRES_USER"], password=os.environ["POSTGRES_PASSWORD"],
                                connect_timeout=4)
    with owner() as conn, conn.cursor() as cur:
        cur.execute("SELECT name FROM django_migrations WHERE app='sitecontent' AND "
                    "name='0047_merge_feature126_preview_and_lead_privacy'")
        assert cur.fetchone() is not None
        cur.execute("SELECT current_database()")
        assert cur.fetchone() == (FULL_DB,)
    return owner, workspace_db_conn

@contextmanager
def ordinary_api():
    receipts = {}
    with httpx.Client(base_url="http://api-off:5001",trust_env=False,timeout=4) as client:
        assert client.get("/api/site").json()["siteId"] == SITE
        def post(label):
            headers={"X-Tenant-Id":SITE,"Idempotency-Key":f"t011-fixture-{label}"}
            response=client.post("/api/forms/contact",headers=headers,json={"payload":{"name":"Synthetic",
                "email":"synthetic-contact@example.invalid","message":f"Synthetic stage {label}"}})
            assert response.status_code==202
            result=response.json()
            if label in receipts:
                assert result["replayed"] is True and receipts[label]==result["id"]
            else:
                assert result["replayed"] is False and result["status"]=="queued"
                receipts[label]=result["id"]
        yield post,receipts

def test_t011_native_guarded_proxy_stale_rollback_and_real_intake(pg):
    owner, connection = pg
    operator, verifier = uuid4(), uuid4()
    profile, profile_digest = load_runtime_manifest(SITE)
    assert profile["siteId"] == SITE and profile_digest == SELECTED_DIGEST
    repository = SiteReleaseRepository(connection=connection, authorize=lambda _, site, actor, permission:
        site == SITE and actor == (verifier if permission == EVIDENCE else operator))
    read_only = SiteReleaseRepository(connection=connection, authorize=lambda *_: False)
    observed_generations = []

    def read_state(site):
        snapshot = read_only.public_state(site_id=site)
        observed_generations.append(snapshot.snapshot.generation if snapshot.snapshot else None)
        return snapshot

    draft = DRAFT
    assert read_only.public_state(site_id=SITE).mode == "unavailable"

    def synthetic_verified(cur, site, release, manifest, artifact):
        cur.execute("SELECT clock_timestamp()")
        return VerifiedReleaseReport(site, release, manifest, artifact, cur.fetchone()[0],
                                     tuple((x,"passed") for x in sorted(RELEASE_CHECKS)))

    def stage(title, generation):
        selection, source = payload(title, site=SITE)
        first, revision = CASES[title]
        assert revision == generation + 1
        pages = tuple(replace(ref, revision=revision, record_id=UUID(int=first + idx))
                      for idx, ref in enumerate(selection.pages))
        selection = replace(selection, site_revision=profile_digest, pages=pages)
        source = replace(source, site_revision=profile_digest, pages=tuple(
            replace(row, reference=ref) for row, ref in zip(source.pages, pages, strict=True)))
        catalog = PublishedTextCatalog(SITE, profile_digest, selection.seo_revision,
                          tuple((ref.path, ref.record_id) for ref in pages),
                          source.navigation, source.seo, source.redirects)
        manifest = build_captured_manifest(site_id=SITE, selection=selection, source=source)
        release = repository.capture_release(site_id=SITE, actor=operator, expected_generation=generation,
                                             selection=selection, source=catalog)
        candidate = {"release_id":release,"manifest_digest":manifest.digest}
        repository.accept_evidence(site_id=SITE, verifier=verifier, artifact_digest=uuid4().hex * 2,
                                   resolve=synthetic_verified, **candidate)
        return candidate

    def approve(candidate, generation, mode="publish"):
        return repository.approve(site_id=SITE, actor=operator, expected_generation=generation,
                                  mode=mode, **candidate)

    def activate(candidate, generation, approval, mode="publish"):
        repository.activate(site_id=SITE, actor=operator, expected_generation=generation,
                            mode=mode, approval_id=approval, **candidate)

    with (ordinary_api() as (intake, receipts), local_origin(read_state, profile_digest) as upstream,
          local_router(upstream) as (port, observed)):
        phase("intake_before")
        intake("before")
        phase("managed_a")
        assert get(port, "/")[0] == 503
        n = len(observed)
        assert get(port, "/", headers={"X-Tenant-Id":SITE})[0] == 421
        assert get(port, "/", headers={"Forwarded":"host=synthetic.invalid"})[0] == 421
        assert get(port, "/", host="unknown.example")[0] == 421
        assert get(port, "/%2F")[0] == get(port, "/unknown")[0] == 404
        assert get(port, "//")[0] == 400
        assert get(port, "/", method="POST")[0] == 405
        assert len(observed) == n
        legacy = get(port, "/fixed-static.js", host=LEGACY_HOST)
        assert legacy[0:2] == (200, LEGACY_JS) and legacy[2]["x-lab-cache"] == "MISS"
        assert get(port,"/fixed-static.js",host=LEGACY_HOST)[2]["x-lab-cache"] == "HIT"
        assert get(port,"/fixed-static.js")[0] == 404
        a = stage("Original synthetic", 0)
        activate(a, 0, approve(a, 0))
        status, a_body, a_hdr = get(port, "/")
        assert status == 200 and b"Original synthetic" in a_body
        assert a_hdr["x-lab-cache"] == "BYPASS" and a_hdr["cache-control"].startswith("no-store")
        assert a_hdr["x-robots-tag"] == "noindex, nofollow"
        assert get(port, "/", method="HEAD")[1] == b""
        b, c = stage("Replacement synthetic", 1), stage("Stale competitor", 1)
        approval_b, approval_c = approve(b,1), approve(c,1)
        phase("intake_a")
        intake("active-a")
        phase("managed_b_stale")
        activate(b, 1, approval_b)
        with pytest.raises(ReleaseError, match="site_release_stale"):
            activate(c, 1, approval_c)
        status, b_body, b_hdr = get(port, "/", headers={"If-None-Match":a_hdr["etag"]})
        assert status == 200 and b"Replacement synthetic" in b_body and b_body != a_body
        assert b_hdr["x-lab-cache"] == "BYPASS" and b_hdr["etag"] != a_hdr["etag"]
        assert get(port, "/old")[0] == 301 and get(port, "/sitemap.xml")[0] == 200
        assert get(port, "/not-published")[0] == 404
        phase("intake_b")
        intake("active-b")
        phase("rollback_a")
        activate(a, 2, approve(a,2,mode="rollback"), mode="rollback")
        phase("intake_after")
        intake("restored-a")
        intake("before")
        status, recovered, recovered_hdr = get(port, "/", headers={"If-None-Match":a_hdr["etag"]})
        assert status == 200 and recovered == a_body and recovered_hdr["x-lab-cache"] == "BYPASS"
        assert len({a_hdr["etag"], b_hdr["etag"], recovered_hdr["etag"]}) == 3
        assert {generation for generation in observed_generations if generation} == {1, 2, 3}
        assert len(observed) == len(observed_generations)
        assert get(port, "/fixed-static.js", host=LEGACY_HOST)[1] == LEGACY_JS
        phase("persistence")
        with owner() as conn, conn.cursor() as cur:
            cur.execute("SELECT state, version, body FROM sitecontent_contentrecord WHERE id=%s", (str(draft),))
            assert cur.fetchone() == ("draft",7,"not public")
            cur.execute("""SELECT sub.id::text, sub.status, ob.adapter, ob.status, ob.attempts, ob.delivered_at
                         FROM sitecontent_formsubmission sub JOIN sitecontent_formdeliveryoutbox ob
                           ON ob.submission_id=sub.id WHERE sub.site_id=%s ORDER BY sub.id""",(SITE,))
            assert cur.fetchall() == [(ident,"queued","disabled","queued",0,None)
                                        for ident in sorted(receipts.values())]
            cur.execute("SELECT COUNT(*) FROM api_email_outbox")
            assert cur.fetchone() == (0,)
        rate_keys = list(get_client().scan_iter(match=tenant_key('rate-limit',SITE,'public_form') + ':*'))
        assert rate_keys and sum(int(get_client().get(key)) for key in rate_keys)==5
        print("real ordinary intake before/A/B/rollback retained; replay idempotent; Redis counted requests; delivery disabled")
        print("routed A/B/A; stale approval refused; real upstream checks and unchanged no-store BYPASS")
        print("synthetic legacy-only cache MISS→HIT; no managed fallthrough; fixture draft intact")


if __name__ == "__main__":
    try:
        test_t011_native_guarded_proxy_stale_rollback_and_real_intake(pg())
    except (Exception, pytest.fail.Exception):
        print(f"t011-trial:{PHASE}", file=sys.stderr, flush=True)
        raise SystemExit(1) from None
    print("t011-proof:managed_aba_stale_and_ordinary_intake_disabled_delivery", flush=True)
