"""Native acceptance for an explicitly designated disposable loopback database."""

from __future__ import annotations

import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit
from uuid import UUID, uuid4

_ADMIN = os.environ.get("BASE2_SEO_TEST_ADMIN_DSN", "")
_RUNTIME = os.environ.get("DATABASE_URL", "")


def _disposable(dsn: str) -> bool:
    url = urlsplit(dsn)
    return url.hostname == "127.0.0.1" and url.path == "/seo_test" and bool(url.port)


@unittest.skipUnless(_disposable(_ADMIN) and _disposable(_RUNTIME), "requires disposable native SEO database")
class SeoDraftPostgresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg2
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from psycopg2.extras import Json

        from api.routes.site_lifecycle_seo import router

        cls.owner, cls.member, cls.other = (uuid4() for _ in range(3))
        nonce = uuid4().hex[:8]
        cls.site_a, cls.site_b, cls.disabled = (f"seo-{slug}-{nonce}" for slug in ("one", "two", "off"))
        cls.base = uuid4()
        cls.catalog = [
            {"path": "/", "title": "Home", "public": True, "indexable": True},
            {"path": "/about", "title": "About", "public": True, "indexable": True},
            {"path": "/draft", "title": "Draft", "public": False, "indexable": False},
        ]
        with psycopg2.connect(_ADMIN) as conn, conn.cursor() as cur:
            for user in (cls.owner, cls.member, cls.other):
                cur.execute(
                    "INSERT INTO api_auth_users(id,email,password_hash) VALUES (%s,%s,'fixture-archive')",
                    (str(user), f"{user.hex}@example.test"),
                )
            for site, user, enabled in (
                (cls.site_a, cls.owner, True), (cls.site_b, cls.other, True), (cls.disabled, cls.owner, False)
            ):
                org = str(uuid4())
                cur.execute(
                    "INSERT INTO api_identity_organizations(id,tenant_id,name) VALUES (%s,%s,'Fixture')",
                    (org, site),
                )
                cur.execute(
                    "INSERT INTO api_identity_memberships(organization_id,user_id,role) VALUES (%s,%s,'owner')",
                    (org, str(user)),
                )
                if site == cls.site_a:
                    cur.execute(
                        "INSERT INTO api_identity_memberships(organization_id,user_id,role) VALUES (%s,%s,'editor')",
                        (org, str(cls.member)),
                    )
                cur.execute(
                    """INSERT INTO sitecontent_siteseodraft
                        (site_id,enabled,version,route_catalog,approved_share_image_paths,reserved_paths,
                         metadata,redirects,created_at,updated_at)
                        VALUES (%s,%s,%s,%s,%s,'[]','{}','{}',NOW(),NOW())""",
                    (site, enabled, str(cls.base), Json(cls.catalog), Json(["/media/cover.jpg"])),
                )
        app = FastAPI()
        app.include_router(router, prefix="/api")
        cls.client = TestClient(app, base_url="https://example.test")

    def call(self, *, site=None, user=None, method="GET", body=None, request_site=None, extra=None):
        from api.auth.tokens import create_access_token

        site = site or self.site_a
        user = user or self.owner
        token = create_access_token(subject=str(user), email="fixture@example.test", ttl_minutes=5)
        headers = {"Authorization": f"Bearer {token}", "X-Tenant-Id": request_site or site} | (extra or {})
        return self.client.request(method, f"/api/owner/v1/sites/{site}/seo-draft", headers=headers, json=body)

    def test_1_authority_hides_non_owner_cross_site_and_disabled_records(self):
        good = self.call()
        self.assertEqual(good.status_code, 200, good.text)
        self.assertEqual(good.headers["Cache-Control"], "private, no-store")
        self.assertEqual(good.json()["approvedShareImagePaths"], ["/media/cover.jpg"])
        self.assertEqual(self.call(user=self.member).status_code, 404)
        self.assertEqual(self.call(site=self.site_b).status_code, 404)
        self.assertEqual(self.call(site=self.site_b, request_site=self.site_a).status_code, 404)
        self.assertEqual(self.call(site=self.disabled).status_code, 404)
        self.assertEqual(self.call(site=self.site_b, user=self.other).status_code, 200)

    def test_2_persisted_changes_validate_shared_canonical_rules_and_compare_versions(self):
        original = self.call().json()
        change = {
            "siteId": self.site_a,
            "expectedVersion": original["version"],
            "change": {"type": "upsertRedirect", "sourcePath": "/about/", "targetPath": "/", "statusCode": 308},
        }
        rejected = self.call(method="PATCH", body=change)
        self.assertEqual(rejected.status_code, 422, rejected.text)
        self.assertEqual(rejected.json()["detail"], "redirect_source_collision")
        self.assertEqual(self.call().json()["version"], original["version"])
        change["change"]["sourcePath"] = "/past/"
        saved = self.call(method="PATCH", body=change)
        self.assertEqual(saved.status_code, 200, saved.text)
        response = saved.json()
        self.assertNotEqual(response["version"], original["version"])
        self.assertIn({"sourcePath": "/past", "targetPath": "/", "statusCode": 308}, response["redirects"])
        self.assertEqual(self.call(method="PATCH", body=change).status_code, 409)
        self.assertEqual(self.call().json(), response)
        self.assertEqual(self.call(site=self.site_b, user=self.other).json()["redirects"], [])

    def test_3_concurrent_writers_and_candidate_capture(self):
        from api.db import db_conn
        from api.repositories.site_lifecycle_seo import DraftVersionConflict, SeoDraftRepository, capture_seo_candidate
        from api.services.site_lifecycle_seo import ReleasePage, SeoDefaults

        current = UUID(self.call().json()["version"])

        def edit(title):
            try:
                return SeoDraftRepository().edit(
                    site_id=self.site_a, user_id=self.owner, expected_version=current,
                    change={"type": "metadata", "path": "/draft", "metadata": {"title": title}},
                )
            except DraftVersionConflict:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = tuple(pool.map(edit, ("One label", "Two labels")))
        self.assertEqual(sum(item is not None for item in outcomes), 1)
        live = self.call().json()
        self.assertIn(live["pages"][2]["metadata"]["title"], {"One label", "Two labels"})
        with db_conn(tenant_id=self.site_a) as conn, conn.cursor() as cur:
            result = capture_seo_candidate(
                cursor=cur, site_id=self.site_a, expected_version=UUID(live["version"]),
                page_inventory=tuple(ReleasePage(**page) for page in self.catalog),
                approved_media_paths=("/media/cover.jpg",),
                defaults=SeoDefaults("example.test", "%s", "Default", True),
            )
            self.assertNotIn("/draft", result["metadata"])
            self.assertEqual(result["seoDraftVersion"], live["version"])

    def test_4_native_database_grants_forbid_discovery_and_opt_in_changes(self):
        import psycopg2

        with psycopg2.connect(_RUNTIME) as conn, conn.cursor() as cur:
            cur.execute("SELECT set_config('app.tenant_id',%s,true)", (self.site_a,))
            cur.execute("SELECT site_id FROM sitecontent_siteseodraft")
            self.assertEqual(cur.fetchall(), [(self.site_a,)])
            with self.assertRaises(psycopg2.errors.InsufficientPrivilege):
                cur.execute(
                    "UPDATE sitecontent_siteseodraft SET enabled=FALSE WHERE site_id=%s", (self.site_a,)
                )
            conn.rollback()

    def test_5_cookie_csrf_and_body_bounds(self):
        from api.settings import settings

        current = self.call().json()["version"]
        mutation = {
            "siteId": self.site_a, "expectedVersion": current,
            "change": {"type": "metadata", "path": "/", "metadata": {"title": "a" * 9_000}},
        }
        oversized = self.call(method="PATCH", body=mutation)
        self.assertEqual(oversized.status_code, 413)
        mutation["change"]["metadata"]["title"] = "safe"
        cookie = f"{settings.SESSION_COOKIE_NAME}=fixture; {settings.CSRF_COOKIE_NAME}=fixture-csrf"
        self.assertEqual(self.call(method="PATCH", body=mutation, extra={"Cookie": cookie}).status_code, 403)
        self.assertEqual(
            self.call(
                method="PATCH", body=mutation, extra={"Cookie": cookie, "X-CSRF-Token": "fixture-csrf"}
            ).status_code,
            200,
        )


    def test_6_native_audit_and_revoked_owner(self):
        import psycopg2

        version = self.call().json()["version"]
        mutation = {
            "siteId": self.site_a, "expectedVersion": version,
            "change": {"type": "metadata", "path": "/", "metadata": {"title": "private draft text"}},
        }
        saved = self.call(method="PATCH", body=mutation)
        self.assertEqual(saved.status_code, 200, saved.text)
        mutation["expectedVersion"] = saved.json()["version"]
        with psycopg2.connect(_ADMIN) as conn, conn.cursor() as cur:
            cur.execute(
                """SELECT metadata_json FROM api_auth_audit_events
                   WHERE user_id=%s AND action='site_seo_draft.edit' ORDER BY created_at DESC LIMIT 1""",
                (str(self.owner),),
            )
            self.assertEqual(cur.fetchone()[0], {"tenant_id": self.site_a, "action_type": "metadata"})
            cur.execute(
                """UPDATE api_identity_memberships m SET status='suspended'
                    FROM api_identity_organizations o
                   WHERE m.organization_id=o.id AND o.tenant_id=%s AND m.user_id=%s""",
                (self.site_a, str(self.owner)),
            )
        self.assertEqual(self.call().status_code, 404)
        self.assertEqual(self.call(method="PATCH", body=mutation).status_code, 404)


if __name__ == "__main__":
    unittest.main()
