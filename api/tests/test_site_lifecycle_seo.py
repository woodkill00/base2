from __future__ import annotations

import unittest
from xml.etree import ElementTree

from api.services.site_lifecycle_seo import (
    ReleasePage,
    ReviewedRedirect,
    SeoDefaults,
    SeoOverride,
    SeoPolicyError,
    normalize_local_path,
    project_active_seo,
    project_release_manifest_seo,
)

DEFAULTS = SeoDefaults("Example.COM", "%s | Example", "This is the default.", True)
PUBLIC = (
    ReleasePage("/", "Home", True, True),
    ReleasePage("/about", "About", True, True),
    ReleasePage("/draft", "Draft", False, True),
)
IDENTITY = {
    "site_id": "site-a",
    "active_revision": "A",
    "manifest_site_id": "site-a",
    "manifest_revision": "A",
}


class PathTests(unittest.TestCase):
    def test_path_normalization_preserves_case_and_removes_terminal_slash(self):
        for raw, expected in (("/", "/"), ("/News/List/", "/News/List"), ("/read_me-1/~user", "/read_me-1/~user")):
            with self.subTest(raw=raw):
                self.assertEqual(normalize_local_path(raw), expected)

    def test_rejects_nonlocal_or_ambiguous_paths(self):
        for raw in ("", "about", "https://example.com/about", "//example.com", "/a?x=b", "/a#b", "/a//b", "/a/../b",
                    "/a/./b", "/a%2Fb", "/a%20b", "/a\\b", "/a b", "/café", "/" + "a" * 256):
            with self.subTest(raw=raw), self.assertRaisesRegex(SeoPolicyError, "^invalid_local_path$"):
                normalize_local_path(raw)


class ProjectionTests(unittest.TestCase):
    def project(self, **values):
        return project_active_seo(**(IDENTITY | {"opted_in": True, "defaults": DEFAULTS, "pages": PUBLIC} | values))

    def test_unopted_legacy_returns_no_override(self):
        self.assertIsNone(self.project(opted_in=False, manifest_revision="not-active", pages=()))

    def test_identity_checked(self):
        for override in ({"manifest_site_id": "site-b"}, {"manifest_revision": "previous"}):
            with self.subTest(override=override), self.assertRaisesRegex(SeoPolicyError, "^release_identity_mismatch$"):
                self.project(**override)

    def test_default_public_results_and_well_formed_sitemap(self):
        result = self.project(redirects=(ReviewedRedirect("/old/", "/about"),))
        assert result is not None
        self.assertEqual(result.pages["/about"].title, "About | Example")
        self.assertEqual(result.pages["/about"].description, "This is the default.")
        self.assertEqual(result.pages["/about"].canonical_url, "https://example.com/about")
        self.assertEqual(result.pages["/about"].robots, "index,follow")
        self.assertEqual(result.redirects["/old"].location, "/about")
        self.assertEqual(result.redirects["/old"].status_code, 308)
        self.assertNotIn("/draft", result.pages)
        ns = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
        xml = ElementTree.fromstring(result.sitemap_xml())
        self.assertEqual(
            [loc.text for loc in xml.iter(ns + "loc")], ["https://example.com/", "https://example.com/about"]
        )
        with self.assertRaises(TypeError):
            result.pages["/"] = result.pages["/about"]  # type: ignore[index]

    def test_metadata_override_canonical_and_approved_share_image(self):
        pages = PUBLIC + (
            ReleasePage(
                "/about-v2", "About v2", True, True,
                SeoOverride("Title choice", "Description choice", "/about/", "/media/example.jpeg")
            ),
        )
        result = self.project(pages=pages, approved_media_paths=("/media/example.jpeg",))
        assert result is not None
        meta = result.pages["/about-v2"]
        self.assertEqual(meta.title, "Title choice")
        self.assertEqual(meta.description, "Description choice")
        self.assertEqual(meta.canonical_url, "https://example.com/about")
        self.assertEqual(meta.share_image_url, "https://example.com/media/example.jpeg")
        self.assertNotIn("https://example.com/about-v2", result.sitemap_urls)

    def test_canonical_target_must_be_live_public_and_terminal(self):
        aliases = (
            ReleasePage("/first", "First", True, True, SeoOverride(canonical_path="/second")),
            ReleasePage("/second", "Second", True, True, SeoOverride(canonical_path="/about")),
        )
        with self.assertRaisesRegex(SeoPolicyError, "^canonical_chain_or_cycle$"):
            self.project(pages=PUBLIC + aliases)
        with self.assertRaisesRegex(SeoPolicyError, "^invalid_canonical_target$"):
            self.project(pages=PUBLIC + (ReleasePage("/extra", "Extra", True, True, SeoOverride(canonical_path="/draft")),))

    def test_site_and_page_no_index(self):
        private_index = PUBLIC + (ReleasePage("/private-index", "No index", True, False),)
        private_projection = self.project(pages=private_index)
        assert private_projection is not None
        self.assertEqual(private_projection.pages["/private-index"].robots, "noindex,nofollow")
        self.assertNotIn("https://example.com/private-index", private_projection.sitemap_urls)
        blocked_projection = self.project(defaults=SeoDefaults("example.com", "%s", "Description", False))
        assert blocked_projection is not None
        self.assertEqual(blocked_projection.pages["/about"].robots, "noindex,nofollow")
        self.assertEqual(blocked_projection.sitemap_urls, ())

    def test_redirect_conflicts_and_nonterminal_targets(self):
        cases = (
            ((ReviewedRedirect("/about/", "/"),), "redirect_source_collision"),
            ((ReviewedRedirect("/draft", "/"),), "redirect_source_collision"),
            ((ReviewedRedirect("/api/v1", "/about"),), "redirect_source_collision"),
            ((ReviewedRedirect("/Admin", "/about"),), "redirect_source_collision"),
            ((ReviewedRedirect("/old", "/"), ReviewedRedirect("/old/", "/about")), "redirect_source_collision"),
            ((ReviewedRedirect("/old", "/other"), ReviewedRedirect("/other", "/")), "redirect_target_not_canonical_public"),
            ((ReviewedRedirect("/old", "/other"), ReviewedRedirect("/other", "/old")), "redirect_target_not_canonical_public"),
            ((ReviewedRedirect("/old", "/draft"),), "redirect_target_not_canonical_public"),
            ((ReviewedRedirect("/old", "/", 302),), "invalid_redirect_status"),
        )
        for redirects, expected in cases:
            with self.subTest(redirects=redirects), self.assertRaisesRegex(SeoPolicyError, f"^{expected}$"):
                self.project(redirects=redirects)

    def test_rejects_duplicate_route_and_unapproved_share_image(self):
        with self.assertRaisesRegex(SeoPolicyError, "^canonical_path_collision$"):
            self.project(pages=PUBLIC + (ReleasePage("/about/", "Duplicate", True, True),))
        with self.assertRaisesRegex(SeoPolicyError, "^unapproved_share_image$"):
            self.project(
                pages=PUBLIC + (
                    ReleasePage("/image", "Image", True, True, SeoOverride(share_image_path="/media/unreviewed")),
                )
            )

    def test_approved_rollback_projection_does_not_reuse_warmed_candidate_metadata(self):
        args = {"opted_in": True, "defaults": DEFAULTS, "page_inventory": PUBLIC}
        a = project_release_manifest_seo(
            **IDENTITY, **args, manifest_metadata={"/about": {"title": "Release A"}},
            manifest_redirects={"/old": {"targetPath": "/about", "statusCode": 308}}
        )
        revision_b = IDENTITY | {"active_revision": "B", "manifest_revision": "B"}
        b = project_release_manifest_seo(
            **revision_b, **args, manifest_metadata={"/about": {"title": "Release B"}},
            manifest_redirects={"/old": {"targetPath": "/", "statusCode": 301}}
        )
        assert a is not None and b is not None
        self.assertEqual(("A", "Release A", "/about"), (a.release_revision, a.pages["/about"].title, a.redirects["/old"].location))
        self.assertEqual(("B", "Release B", "/"), (b.release_revision, b.pages["/about"].title, b.redirects["/old"].location))
        with self.assertRaisesRegex(SeoPolicyError, "^release_identity_mismatch$"):
            project_release_manifest_seo(
                **(revision_b | {"active_revision": "A"}), **args,
                manifest_metadata={}, manifest_redirects={}
            )
        restored = project_release_manifest_seo(
            **IDENTITY, **args, manifest_metadata={"/about": {"title": "Release A"}},
            manifest_redirects={"/old": {"targetPath": "/about", "statusCode": 308}}
        )
        self.assertEqual(a, restored)

    def test_release_manifest_adapter_rejects_orphaned_and_extra_fields(self):
        args = IDENTITY | {
            "opted_in": True, "defaults": DEFAULTS, "page_inventory": PUBLIC, "manifest_redirects": {}
        }
        for metadata, expected in (
            ({"/unmatched": {"title": "A"}}, "invalid_metadata_route"),
            ({"/draft": {"title": "A"}}, "invalid_metadata_route"),
            ({"/about": {"unexpected": "A"}}, "invalid_metadata"),
        ):
            with self.subTest(metadata=metadata), self.assertRaisesRegex(SeoPolicyError, f"^{expected}$"):
                project_release_manifest_seo(**args, manifest_metadata=metadata)


if __name__ == "__main__":
    unittest.main()
