from __future__ import annotations

import os
import unittest
from contextlib import closing
from dataclasses import replace
from unittest.mock import patch
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from api.repositories.site_lifecycle_seo import DraftVersionConflict
from api.repositories.site_seo_release_bridge import capture_profile_seo, seo_revision_digest
from api.scripts.provision_seo_pilot import _local_database_config, run
from api.services.lifecycle_release import ReleaseError
from api.services.lifecycle_release_capture import (
    CaptureSelection,
    NavigationLink,
    PageReference,
    PublishedSiteSource,
    PublicPageRevision,
    build_captured_manifest,
)
from api.services.site_seo_profile_inventory import SeoInventoryUnavailable, StoredPage, compose_profile_inventory
from api.site_manifest import load_runtime_manifest

SITE = "journey-reference"


def inventory_with(pages=()):
    profile, exact = load_runtime_manifest(SITE)
    return compose_profile_inventory(site_id=SITE, profile=profile, profile_digest=exact, stored_pages=pages)


def _capture_source(inventory, draft_version):
    revision = seo_revision_digest(site_id=inventory.site_id, version=draft_version)
    reference = PageReference("/", uuid4(), 1)
    selection = CaptureSelection(inventory.site_id, inventory.profile_digest, revision, (reference,), ())
    source = PublishedSiteSource(
        inventory.site_id,
        inventory.profile_digest,
        revision,
        (PublicPageRevision(inventory.site_id, reference, "published", False, "Pilot home", "", "Body"),),
        (NavigationLink("Home", "/"),),
        (),
        (),
        (),
    )
    return selection, source


class SeoInventoryTests(unittest.TestCase):
    def test_verified_profile_does_not_turn_protected_navigation_or_draft_into_public(self):
        inventory = inventory_with((
            StoredPage("doc-page", "ready", "Ready", "published", True),
            StoredPage("portfolio-item", "draft", "Draft", "in_review", True),
            StoredPage("page", "not-a-rendered-route", "Not exposed", "published", True),
        ))
        pages = {page.path: page for page in inventory.routes}
        self.assertTrue(pages["/docs/ready"].public)
        self.assertFalse(pages["/portfolio/draft"].public)
        self.assertNotIn("/media", pages)
        self.assertNotIn("/settings", pages)
        self.assertNotIn("/not-a-rendered-route", pages)
        self.assertEqual(inventory.approved_share_paths, ())

    def test_site_profile_identity_fails_closed(self):
        profile, exact = load_runtime_manifest("ember-studio")
        with self.assertRaisesRegex(SeoInventoryUnavailable, "seo_inventory_profile_mismatch"):
            compose_profile_inventory(site_id=SITE, profile=profile, profile_digest=exact, stored_pages=())

    def test_loopback_connection_is_explicit_and_cannot_suppress_source_scope(self):
        self.assertEqual(_local_database_config("postgresql://owner@127.0.0.1:54440/pilot")["host"], "127.0.0.1")
        for value in (
            "", "postgresql://owner@example.test:54440/pilot", "postgresql://owner@localhost:54440/pilot",
            "postgresql://owner@127.0.0.1:54440/pilot?target_session_attrs=read-write",
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                _local_database_config(value)

    def test_pilot_operator_requires_development_and_exact_profile(self):
        with (
            patch.dict(os.environ, {"ENV": "production", "SITE_PROFILE": SITE, "BASE2_SITE_OWNER_PILOT_SITE": SITE}),
            patch("psycopg2.connect") as connection,
            self.assertRaisesRegex(ValueError, "seo_pilot_not_admitted"),
        ):
            run(site_id=SITE, actor=uuid4(), expected_version=None)
        connection.assert_not_called()

    def test_m2_bridge_is_revision_bound_and_does_not_invent_share_image(self):
        profile = inventory_with()
        version = uuid4()
        selection, source = _capture_source(profile, version)
        with patch("api.repositories.site_seo_release_bridge.capture_seo_candidate") as capture:
            capture.return_value = {"metadata": {"/": {"title": "SEO title"}}, "redirects": {}}
            bridge = capture_profile_seo(
                cursor=object(), selection=selection, source=source, inventory=profile, expected_seo_version=version,
            )
            manifest = build_captured_manifest(site_id=SITE, selection=selection, source=bridge)
            self.assertEqual(manifest.payload()["metadata"]["/"]["title"], "SEO title")
            self.assertTrue(manifest.payload()["sourceRevisions"]["seo"] == selection.seo_revision)
            self.assertEqual(capture.call_args.kwargs["approved_media_paths"], ())
            with self.assertRaisesRegex(ReleaseError, "site_release_source_stale"):
                capture_profile_seo(
                    cursor=object(), selection=selection, source=source, inventory=profile,
                    expected_seo_version=uuid4(),
                )
            with self.assertRaisesRegex(ReleaseError, "site_release_source_unavailable"):
                capture_profile_seo(
                    cursor=object(), selection=selection, source=source,
                    inventory=replace(profile, approved_share_paths=("/not-a-proof.png",)),
                    expected_seo_version=version,
                )
            self.assertEqual(capture.call_count, 1)


_ADMIN = os.environ.get("BASE2_SEO_TEST_ADMIN_DSN", "")
_RPC = os.environ.get("DATABASE_URL", "")


def disposable(dsn: str) -> bool:
    parsed = urlsplit(dsn)
    return parsed.hostname == "127.0.0.1" and parsed.path == "/seo_test" and bool(parsed.port)


@unittest.skipUnless(disposable(_ADMIN) and disposable(_RPC), "requires disposable SEO Postgres")
class SeoProvisionPostgresTests(unittest.TestCase):
    def test_provision_and_refresh_exact_profile_with_verified_owner_and_capture(self):
        import psycopg2

        from api.db import db_conn
        from api.repositories.site_lifecycle_seo import SeoDraftRepository

        actor = uuid4()
        with closing(psycopg2.connect(_ADMIN)) as connection, connection, connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO api_auth_users(id,email,password_hash) VALUES (%s,%s,'fixture-archive')",
                (str(actor), f"{actor.hex}@example.test"),
            )
            cursor.execute(
                """INSERT INTO api_identity_organizations(id,tenant_id,name) VALUES (%s,%s,'Fixture')
                   ON CONFLICT (tenant_id) DO UPDATE SET name=api_identity_organizations.name RETURNING id""",
                (str(uuid4()), SITE),
            )
            cursor.execute(
                "INSERT INTO api_identity_memberships(organization_id,user_id,role) VALUES (%s,%s,'owner')",
                (cursor.fetchone()[0], str(actor)),
            )
            for site, slug in ((SITE, "seo-approved-fixture"), ("another-seo-site", "seo-other-fixture")):
                cursor.execute(
                    """INSERT INTO sitecontent_contentrecord
                        (id,site_id,content_type,slug,title,excerpt,body,metadata,state,sitemap_include,search_visible,
                         version,schedule_timezone,schema_version,values,created_at,updated_at,published_at)
                        VALUES (%s,%s,'doc-page',%s,'Fixture documentation','','','{}','published',TRUE,TRUE,
                                1,'',1,'{}',NOW(),NOW(),NOW()) ON CONFLICT (site_id,content_type,slug) DO NOTHING""",
                    (str(uuid4()), site, slug),
                )
            cursor.execute("SELECT version FROM sitecontent_siteseodraft WHERE site_id=%s", (SITE,))
            existing = cursor.fetchone()
        expected = UUID(existing[0]) if existing else None
        settings = {
            "BASE2_SEO_PROVISION_DATABASE_URL": _ADMIN,
            "SITE_PROFILE": SITE,
            "BASE2_SITE_OWNER_PILOT_SITE": SITE,
            "ENV": "development",
        }
        with patch.dict(os.environ, settings):
            first = run(site_id=SITE, actor=actor, expected_version=expected)
            with self.assertRaises(DraftVersionConflict):
                run(site_id=SITE, actor=actor, expected_version=expected)
            second = run(site_id=SITE, actor=actor, expected_version=UUID(first))
        self.assertNotEqual(first, second)
        draft = SeoDraftRepository().read(site_id=SITE, user_id=actor)
        self.assertEqual(draft["version"], second)
        self.assertEqual(draft["approvedShareImagePaths"], [])
        self.assertIn("/portfolio", {page["path"] for page in draft["pages"]})
        self.assertNotIn("/media", {page["path"] for page in draft["pages"]})
        self.assertIn("/docs/seo-approved-fixture", {page["path"] for page in draft["pages"]})
        self.assertNotIn("/docs/seo-other-fixture", {page["path"] for page in draft["pages"]})
        inv = inventory_with()
        selection, source = _capture_source(inv, UUID(second))
        with db_conn(tenant_id=SITE) as conn, conn.cursor() as cursor:
            updated = capture_profile_seo(
                cursor=cursor, selection=selection, source=source, inventory=inv, expected_seo_version=UUID(second),
            )
        self.assertIn("Pilot home", updated.seo[0].title)
