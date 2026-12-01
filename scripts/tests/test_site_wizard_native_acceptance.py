from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from scripts.python import site_wizard_native_acceptance as subject


class WizardNativeHarnessPortableTests(unittest.TestCase):
    def test_without_run_flag_is_side_effect_free(self):
        result = subprocess.run(
            [sys.executable, "-m", "scripts.python.site_wizard_native_acceptance"],
            cwd=subject.ROOT, capture_output=True, text=True, check=True,
        )
        self.assertEqual(json.loads(result.stdout), {
            "scope": subject.SCOPE, "status": "plan_only", "native_resources_created": 0,
        })
        self.assertEqual(result.stderr, "")

    def test_distinct_synthetic_identities_and_never_real_contact_targets(self):
        a, b = subject.case("a"), subject.case("b")
        self.assertNotEqual(a["attempt_id"], b["attempt_id"])
        self.assertNotEqual(a["project"], b["project"])
        for item in (a, b):
            self.assertRegex(item["profile_id"], r"^pilot-[ab]-[a-f0-9]{12}$")
            self.assertTrue(item["email"].endswith("@example.test"))
        with self.assertRaisesRegex(subject.AcceptanceError, "unknown_fixture"):
            subject.case("customer")

    def test_bad_source_and_unpinned_base_are_rejected(self):
        engine = Mock()
        sha = "d" * 40
        with self.assertRaisesRegex(subject.AcceptanceError, "expected_six_pinned_base_images"):
            subject.validate_bases(engine, {"web": "web:latest"}, sha)
        engine.run.assert_not_called()
        bases = {role: f"example.test/{role}@sha256:" + "a" * 64
                 for role in subject.preview.IMAGE_ROLES}
        engine.run.side_effect = lambda args: json.dumps([{
            "RepoDigests": [args[-1]], "Config": {"Labels": {
                "org.opencontainers.image.revision": "f" * 40,
            }},
        }])
        with self.assertRaisesRegex(subject.AcceptanceError, "base_image_source_mismatch"):
            subject.validate_bases(engine, bases, sha)

    def test_fixture_writes_only_named_synthetic_contract(self):
        cfg = subject.case("a")
        engine = Mock()
        with patch.object(subject, "_sql", return_value="1|1") as query:
            subject._synthetic_rows(engine, Path("/fake-root"), cfg)
            self.assertIn("'gallery-item','native-wizard-test'", query.call_args.args[-1])
            subject._verify_contact(engine, Path("/fake-root"), cfg)
            self.assertIn("o.adapter='disabled' AND o.status='queued' AND o.attempts=0",
                          query.call_args.args[-1])
        with patch.object(subject, "_sql", return_value="0|1"):
            with self.assertRaisesRegex(subject.AcceptanceError, "contact_or_disabled_delivery_not_proven"):
                subject._verify_contact(engine, Path("/fake-root"), cfg)

    def test_image_context_only_copies_generated_output(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            child = root / "child"
            api = child / "api" / "site_profiles"
            api.mkdir(parents=True)
            (api / "index.json").write_text("{}")
            (child / ".env").write_text("sentinel")
            rendered = root / "context"
            rendered.mkdir()
            path = subject._image_context(child, rendered, "api", "example.test/api@sha256:" + "a" * 64)
            self.assertEqual(sorted(path.iterdir()), [path / "Dockerfile", path / "generated"])
            self.assertEqual(list((path / "generated").iterdir()), [path / "generated/index.json"])
            self.assertIn("COPY generated/ /app/api/site_profiles/", (path / "Dockerfile").read_text())

    def test_web_image_context_allows_nginx_to_read_restrictive_host_build(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            child = root / "child"
            assets = child / "react-app" / "build" / "assets"
            original = os.umask(0o077)
            try:
                assets.mkdir(parents=True)
                (assets / "site.js").write_text("/* synthetic */")
                (assets.parent / "index.html").write_text("<main>synthetic</main>")
                rendered = root / "context"
                rendered.mkdir()
                context = subject._image_context(
                    child, rendered, "web", "example.test/web@sha256:" + "a" * 64,
                )
            finally:
                os.umask(original)
            self.assertEqual(assets.stat().st_mode & 0o777, 0o700)
            self.assertEqual((assets.parent / "index.html").stat().st_mode & 0o777, 0o600)
            self.assertEqual(context.stat().st_mode & 0o777, 0o700)
            self.assertEqual((context / "generated").stat().st_mode & 0o777, 0o755)
            self.assertEqual((context / "generated/assets").stat().st_mode & 0o777, 0o755)
            self.assertEqual((context / "generated/assets/site.js").stat().st_mode & 0o777, 0o644)
            self.assertEqual((context / "generated/index.html").stat().st_mode & 0o777, 0o644)

    @unittest.skipUnless(shutil.which("node"), "Node absent")
    def test_native_browser_accepts_actual_python_site_fixture_schema(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            original = subject.ROOT / "react-app/e2e/journeys/site-wizard-native.mjs"
            browser = root / original.name
            shutil.copyfile(original, browser)
            fake = root / "node_modules/@playwright/test"
            fake.mkdir(parents=True)
            (fake / "package.json").write_text(
                '{"type":"module","exports":"./stub.mjs"}', encoding="utf8",
            )
            (fake / "stub.mjs").write_text(
                'export const expect = {}; export const chromium = { launch() {'
                'throw new Error("synthetic_browser_launch_reached"); }};', encoding="utf8",
            )
            sites = [
                {**subject.case(letter), "url": f"https://127.0.0.1:{42001 + i}/",
                 "spki": ("A" if i == 0 else "B") * 43 + "="}
                for i, letter in enumerate(("a", "b"))
            ]

            def stderr(fixtures):
                result = subprocess.run(
                    ["node", str(browser)], input=json.dumps({"sites": fixtures}) + "\n",
                    capture_output=True, text=True, timeout=5,
                )
                self.assertNotEqual(result.returncode, 0)
                return result.stderr

            self.assertIn("synthetic_browser_launch_reached", stderr(sites))
            sites[1]["profile_id"] = sites[0]["profile_id"]
            self.assertIn("invalid_native_wizard_test_scope", stderr(sites))

    @unittest.skipUnless(shutil.which("openssl"), "OpenSSL absent")
    def test_real_openssl_distinct_pinned_preview_keys(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            pins = []
            for profile in ("a", "b"):
                case = root / profile
                case.mkdir()
                subject.preview._tls_and_auth(case, f"synthetic-owner-{profile}")
                pins.append(subject._spki(case / "edge.crt"))
                self.assertEqual((case / "owner-password.txt").stat().st_mode & 0o777, 0o600)
                self.assertRegex(pins[-1], r"^[A-Za-z0-9+/]{43}=$")
            self.assertNotEqual(*pins)


if __name__ == "__main__":
    unittest.main()
