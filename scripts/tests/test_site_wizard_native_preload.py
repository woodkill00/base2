from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.python import site_wizard_native_preload as subject


SHA = "e" * 40


class FakeEngine:
    def __init__(self) -> None:
        self.env = {}
        self.calls = []
        self.preloaded = {}
        self.bad_digest = False

    def run(self, argv, *, timeout=10):
        self.calls.append((list(argv), timeout))
        if argv[0] == "pull":
            ref = argv[-1]
            digest = "bad@sha256:" + "0" * 64 if self.bad_digest else "docker.io/library/" + ref
            self.preloaded[ref] = {"RepoDigests": [digest], "Os": "linux", "Architecture": "amd64",
                                   "Id": "sha256:" + "f" * 64, "Config": {}}
        if argv[:2] == ["image", "inspect"]:
            return json.dumps([self.preloaded[argv[2]]])
        if argv[0] == "build":
            labels = {}
            for i, item in enumerate(argv):
                if item == "--label":
                    key, value = argv[i + 1].split("=", 1)
                    labels[key] = value
            tag = argv[argv.index("--tag") + 1]
            self.preloaded[tag] = {"RepoTags": [tag], "Os": "linux", "Architecture": "amd64",
                                  "Id": "sha256:" + "a" * 64, "Config": {"Labels": labels}}
            self.assert_context(argv)
        return ""

    def assert_context(self, argv):
        assert "--secret" not in argv and "--ssh" not in argv and "--pull=false" in argv
        assert self.env["DOCKER_CONFIG"].endswith("/docker-config")
        context = Path(argv[-1])
        assert context.parent.name == "source"
        assert all("@sha256:" in line for line in
                   Path(argv[argv.index("--file") + 1]).read_text().splitlines()
                   if line.startswith("FROM "))


class WizardNativePreloadTests(unittest.TestCase):
    def setUp(self):
        self.lock = json.loads((subject.ROOT / "scripts/config/site-wizard-native-images.json").read_text())

    def test_plan_does_not_construct_docker_engine(self):
        result = subprocess.run([sys.executable, "-m", "scripts.python.site_wizard_native_preload"],
                                cwd=subject.ROOT, check=True, capture_output=True, text=True)
        self.assertEqual(json.loads(result.stdout), {"status": "plan_only", "native_resources_created": 0})

    def test_authentication_is_digest_and_official_expected_repository(self):
        for ref in ("nginx:latest", "another.tld/nginx@sha256:" + "f" * 64,
                    "library/nginx@sha256:" + "f" * 64, "redis@sha256:" + "f" * 64):
            pins = {**self.lock["images"], "edge": ref}
            with self.subTest(ref=ref), self.assertRaisesRegex(subject.PreloadError, "untrusted_image_reference"):
                subject._read_lock({**self.lock, "images": pins})

    def test_actual_dockerfile_contract_with_controlled_from_overrides(self):
        pins = subject._read_lock(self.lock)
        for stage, source in subject.SOURCES.items():
            rendered = subject._override_dockerfile(
                (subject.ROOT / source / "Dockerfile").read_text(), stage, pins,
            )
            self.assertEqual(rendered.count("@sha256:"), 2 if stage == "web" else 1)
        with self.assertRaisesRegex(subject.PreloadError, "unexpected_checked_in_base_stage"):
            subject._override_dockerfile("FROM\tnginx:latest\n", "api", pins)
        with self.assertRaisesRegex(subject.PreloadError, "unexpected_external_build_frontend"):
            subject._override_dockerfile("# syntax=example.invalid/frontend\n", "api", pins)

    def test_pull_and_build_six_inputs_for_exact_revision(self):
        engine = FakeEngine()

        def archive(commit, root):
            self.assertEqual(commit, SHA)
            for source in subject.SOURCES.values():
                context = root / "source" / source
                context.mkdir(parents=True)
                (context / "Dockerfile").write_bytes((subject.ROOT / source / "Dockerfile").read_bytes())

        with patch.object(subject, "_exact_commit", return_value=SHA), patch.object(subject, "_archive", archive):
            bases = subject._run(self.lock, engine)
        self.assertEqual(set(bases), subject.preview.IMAGE_ROLES)
        self.assertEqual(len([call for call, _ in engine.calls if call[0] == "build"]), 3)
        self.assertEqual(len([call for call, _ in engine.calls if call[0] == "pull"]), 6)
        self.assertEqual(bases["api"]["ref"], f"base2-wizard-native-base-api:{SHA}")
        self.assertEqual(bases["postgres"], self.lock["images"]["postgres"])
        self.assertEqual(bases["api"]["id"], "sha256:" + "a" * 64)
        self.assertFalse(any("push" in call or "login" in call for call, _ in engine.calls))

    def test_pulled_digest_mismatch_blocks_entire_build(self):
        engine = FakeEngine()
        engine.bad_digest = True
        with patch.object(subject, "_exact_commit", return_value=SHA), patch.object(subject, "_archive") as export:
            with self.assertRaisesRegex(subject.PreloadError, "pinned_repository_digest_not_available"):
                subject._run(self.lock, engine)
        export.assert_not_called()
        self.assertFalse(any(call[0] == "build" for call, _ in engine.calls))

    def test_local_tag_does_not_replace_content_identity(self):
        engine = FakeEngine()
        digest = "sha256:" + "1" * 64
        roles = {key: f"fixture-{key}@{digest}" for key in subject.preview.IMAGE_ROLES}
        tag = f"base2-wizard-native-base-web:{SHA}"
        roles["web"] = {"ref": tag, "id": "sha256:" + "0" * 64}
        engine.preloaded[tag] = {"RepoTags": [tag], "Id": digest, "Config":
                                 {"Labels": {"org.opencontainers.image.revision": SHA}}}
        for role in set(roles) - {"web"}:
            ref = roles[role]
            engine.preloaded[ref] = {"RepoDigests": [ref], "Id": digest, "Config":
                                     {"Labels": {"org.opencontainers.image.revision": SHA}}}
        with self.assertRaisesRegex(subject.acceptance.AcceptanceError, "missing_pinned_local_base_digest"):
            subject.acceptance.validate_bases(engine, roles, SHA)
