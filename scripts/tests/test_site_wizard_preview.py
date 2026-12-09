import json
import os
import subprocess
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from scripts.python import site_wizard_preview as subject
from scripts.python.site_wizard_runner import ROOT, execute_generation


class FakeEngine:
    def __init__(self, *, commit, profile, attempt, port="127.0.0.1:43210"):
        self.commit, self.profile, self.attempt = commit, profile, attempt
        self.port = port
        self.commands = []
        self.running = False
        self.colliding = False

    def run(self, args, *, timeout=10):
        self.commands.append((args, timeout))
        if args[:2] == ["image", "inspect"]:
            return json.dumps([{"RepoDigests": [args[2]], "Config": {"Env": ["PG_MAJOR=16"], "Labels": {
                "org.opencontainers.image.revision": self.commit,
                "dev.base2.preview.profile": self.profile,
                "dev.base2.preview.csrf": f"{subject.project_name(self.attempt)}_csrf",
            }}}])
        if args[0] != "compose":
            if self.colliding and len(args) < 5 and args[0] == "ps":
                return "other"
            return "ours" if self.running else ""
        if "up" in args:
            self.running = True
        if "down" in args:
            self.running = False
        if "port" in args:
            return self.port
        return ""


class PreviewTopologyTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.attempt = str(uuid.uuid4())
        self.commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
        self.profile = "local-pilot"
        self.images = {role: f"example.test/local/{role}@sha256:" + "6" * 64 for role in subject.IMAGE_ROLES}
        self.images["edge"] = "example.test/local/nginx@sha256:" + "4" * 64

    def compose(self, attempt=None):
        return subject.render_compose(attempt or self.attempt, self.profile, self.images, launch=self.root)

    def generate(self):
        result = execute_generation({
            "attempt_id": self.attempt, "profile_id": self.profile, "name": "Pilot Studio",
            "description": "A local portfolio trial.", "modules": ["gallery", "forms"],
            "theme": "obsidian",
        }, source_commit=self.commit, state_root=self.root)
        self.assertEqual(result["status"], "generated")

    def start(self, engine):
        return subject.start(state=self.root, source_commit=self.commit, attempt=self.attempt,
                             images=self.images, engine=engine)

    def test_only_one_ephemeral_loopback_port_and_no_socket_host_or_remote_ingress(self):
        output = self.compose()
        self.assertEqual(output["name"], subject.project_name(self.attempt))
        self.assertTrue(output["networks"]["private"]["internal"])
        ports = {name: service["ports"] for name, service in output["services"].items() if "ports" in service}
        self.assertEqual(ports, {"edge": [{"target": 8443, "host_ip": "127.0.0.1", "protocol": "tcp", "published": "0"}]})
        for name, service in output["services"].items():
            self.assertEqual(service["networks"], ["private", "ingress"] if name == "edge" else ["private"])
            self.assertEqual(service["pull_policy"], "never")
            self.assertEqual(service["labels"], {subject.OWNER_LABEL: self.attempt})
            self.assertNotIn("build", service)
            self.assertNotIn("privileged", service)
            self.assertNotIn("network_mode", service)
            self.assertNotIn("docker.sock", json.dumps(service))
        self.assertTrue(all(volume["labels"][subject.OWNER_LABEL] == self.attempt for volume in output["volumes"].values()))

    def test_database_readiness_requires_tcp_before_role_bootstrap(self):
        services = self.compose()["services"]
        probe = services["postgres"]["healthcheck"]["test"]
        self.assertEqual(probe[probe.index("-h") + 1], "127.0.0.1")
        self.assertEqual(services["roles"]["depends_on"], {"postgres": {"condition": "service_healthy"}})

    def test_children_have_different_names_storage_credentials_and_cookies(self):
        a, b = self.compose(), self.compose(str(uuid.uuid4()))
        self.assertNotEqual(a["name"], b["name"])
        for field in ("CSRF_COOKIE_NAME", "SESSION_COOKIE_NAME", "JWT_SECRET", "TOKEN_PEPPER"):
            self.assertNotEqual(a["services"]["api"]["environment"][field], b["services"]["api"]["environment"][field])
        self.assertNotEqual(a["services"]["postgres"]["environment"]["POSTGRES_PASSWORD"],
                            b["services"]["postgres"]["environment"]["POSTGRES_PASSWORD"])

    def test_rejects_unpinned_images_and_wrong_local_project_tags(self):
        with self.assertRaisesRegex(subject.PreviewError, "invalid_local_preview_images"):
            subject.render_compose(self.attempt, self.profile, {**self.images, "web": "app:latest"}, launch=self.root)
        with self.assertRaisesRegex(subject.PreviewError, "invalid_local_preview_images"):
            subject.render_compose(self.attempt, self.profile, {
                **self.images, "web": {"ref": "base2-wizard-web:" + "1" * 32, "id": "sha256:" + "1" * 64},
            }, launch=self.root)

    def test_edge_has_tls_basic_guard_and_only_required_api_routing(self):
        edge = subject.render_edge(self.profile)
        self.assertIn("listen 8443 ssl", edge)
        self.assertIn('auth_basic "Base2 local preview"', edge)
        self.assertIn("location /api/ { return 404; }", edge)
        self.assertIn(f"proxy_set_header X-Tenant-Id {self.profile}", edge)
        self.assertIn('proxy_set_header Authorization ""', edge)
        self.assertNotIn("/api/auth/", edge)

    def test_bounded_edge_content_regex_is_one_quoted_nginx_argument(self):
        edge = subject.render_edge(self.profile)
        self.assertIn('location ~ "^/api/content/[a-z][a-z0-9-]{0,159}/[a-z][a-z0-9-]{0,159}$" {', edge)
        self.assertIn("location /api/ { return 404; }", edge)

    def test_edge_auth_hash_is_worker_readable_inside_private_launch_directory(self):
        launch = self.root / "preview-fixture"
        launch.mkdir(mode=0o700)
        old = os.umask(0o077)
        try:
            subject._private_write(launch / "edge.auth", "owner:synthetic-hash", mode=0o644)
            subject._private_write(launch / "owner-password.txt", "synthetic-secret")
        finally:
            os.umask(old)
        self.assertEqual(launch.stat().st_mode & 0o777, 0o700)
        self.assertEqual((launch / "edge.auth").stat().st_mode & 0o777, 0o644)
        self.assertEqual((launch / "owner-password.txt").stat().st_mode & 0o777, 0o600)

    def test_no_engine_start_for_unverified_image_metadata(self):
        self.generate()
        engine = FakeEngine(commit="b" * 40, profile=self.profile, attempt=self.attempt)
        with self.assertRaisesRegex(subject.PreviewError, "local_image_profile_mismatch"):
            self.start(engine)
        self.assertFalse(any("up" in args for args, _ in engine.commands))

    def test_existing_foreign_project_is_never_started_or_removed(self):
        self.generate()
        engine = FakeEngine(commit=self.commit, profile=self.profile, attempt=self.attempt)
        engine.colliding = True
        with self.assertRaisesRegex(subject.PreviewError, "preview_project_collision"):
            self.start(engine)
        self.assertFalse(any("up" in args or "down" in args for args, _ in engine.commands))

    def test_port_collision_cleans_owned_attempt_before_a_deliberate_retry(self):
        # Child export and trust binding have independent coverage. This
        # fixture exercises only collision handling and scoped cleanup.
        attempt_root = self.root / self.attempt
        attempt_root.mkdir(mode=0o700)
        (attempt_root / "site").mkdir(mode=0o700)

        class FirstPortCollision(FakeEngine):
            def run(self, args, *, timeout=10):
                value = super().run(args, timeout=timeout)
                if "up" in args and sum("up" in command for command, _ in self.commands) == 1:
                    raise subject.EngineError(args, subprocess.CalledProcessError(
                        1, args, stderr="address already in use",
                    ))
                return value

        engine = FirstPortCollision(commit=self.commit, profile=self.profile, attempt=self.attempt)
        launch = self.root / self.attempt / "preview"
        with (patch.object(subject, "verified_child", return_value=(attempt_root, self.profile)),
              patch.object(subject, "_stage_api_inputs"),
              patch.object(subject, "_check_edge") as check):
            with self.assertRaises(subject.EngineError) as first:
                self.start(engine)
            self.assertEqual(subject.safe_failure(first.exception)["detail"]["reason"], "port_collision")
            check.assert_not_called()
            self.assertFalse(launch.exists())
            self.assertFalse(engine.running)
            self.assertTrue((self.root / self.attempt / "site").is_dir())
            self.assertEqual(sum("up" in command for command, _ in engine.commands), 1)
            self.assertEqual(sum("down" in command for command, _ in engine.commands), 1)

            result = self.start(engine)
            self.assertEqual(result["status"], "started_unverified_pilot")
            self.assertEqual(result["attempt_id"], self.attempt)
            check.assert_called_once()
            subject.stop(state=self.root, attempt=self.attempt, source_commit=self.commit, engine=engine)
            self.assertFalse(launch.exists())

    def test_wide_or_double_binding_is_cleaned_up_before_readiness(self):
        self.generate()
        engine = FakeEngine(commit=self.commit, profile=self.profile, attempt=self.attempt,
                            port="127.0.0.1:43210\n0.0.0.0:43210")
        with patch.object(subject, "_tls_and_auth"), patch.object(subject, "_check_edge") as check:
            with self.assertRaisesRegex(subject.PreviewError, "preview_binding_unverified"):
                self.start(engine)
            check.assert_not_called()
        self.assertFalse(engine.running)
        self.assertFalse((self.root / self.attempt / "preview").exists())

    def test_api_reads_only_staged_catalogs_through_read_only_mounts(self):
        original = os.umask(0o077)
        try:
            self.generate()
            child = self.root / self.attempt / "site"
            (child / "shared/config/unlisted.json").write_text("not approved")
            engine = FakeEngine(commit=self.commit, profile=self.profile, attempt=self.attempt)
            with patch.object(subject, "_tls_and_auth"), patch.object(subject, "_check_edge"):
                self.start(engine)
        finally:
            os.umask(original)
        launch = self.root / self.attempt / "preview"
        api = json.loads((launch / "compose.json").read_text())["services"]["api"]
        self.assertEqual(launch.stat().st_mode & 0o777, 0o700)
        for relative, staged, target, names in subject.API_INPUTS:
            self.assertIn(f"./{staged}:{target}:ro", api["volumes"])
            self.assertEqual((child / relative).stat().st_mode & 0o777, 0o700)
            self.assertEqual((launch / staged).stat().st_mode & 0o777, 0o755)
            self.assertEqual({item.name for item in (launch / staged).iterdir()}, set(names))
            for name in names:
                item = launch / staged / name
                self.assertEqual(item.stat().st_mode & 0o777, 0o644)
                self.assertEqual(item.read_bytes(), (child / relative / name).read_bytes())

    def test_api_catalog_symlink_stops_before_docker_start(self):
        self.generate()
        child = self.root / self.attempt / "site"
        public = child / "shared/config/module-catalog.json"
        public.unlink()
        public.symlink_to(self.root / self.attempt / "reservation.json")
        engine = FakeEngine(commit=self.commit, profile=self.profile, attempt=self.attempt)
        with patch.object(subject, "_tls_and_auth"), self.assertRaisesRegex(
            subject.PreviewError, "preview_api_inputs_invalid",
        ):
            self.start(engine)
        self.assertFalse(any("up" in args for args, _ in engine.commands))
        self.assertFalse((self.root / self.attempt / "preview").exists())

    def test_early_io_failure_releases_attempt_without_docker_cleanup(self):
        self.generate()
        engine = FakeEngine(commit=self.commit, profile=self.profile, attempt=self.attempt)
        with patch.object(subject, "_private_write", side_effect=OSError("synthetic")):
            with self.assertRaises(OSError):
                self.start(engine)
        self.assertFalse(any("up" in args or "down" in args for args, _ in engine.commands))
        self.assertFalse((self.root / self.attempt / "preview").exists())

    def test_start_failure_and_cleanup_failure_preserved_separately(self):
        self.generate()
        engine = FakeEngine(commit=self.commit, profile=self.profile, attempt=self.attempt,
                            port="0.0.0.0:43210")
        with patch.object(subject, "_tls_and_auth"), patch.object(subject, "_down", side_effect=OSError("secret")):
            with self.assertRaises(subject.PreviewCleanupError) as error:
                self.start(engine)
        self.assertEqual(error.exception.diagnostic, {
            "startup": {"error_code": "preview_binding_unverified"},
            "cleanup": {"error_code": "local_preview_io_failed"},
        })
        self.assertTrue((self.root / self.attempt / "preview" / "compose.json").is_file())

    def test_up_requires_preloaded_images_and_explicit_successful_edge_acceptance(self):
        self.generate()
        engine = FakeEngine(commit=self.commit, profile=self.profile, attempt=self.attempt)
        with patch.object(subject, "_tls_and_auth"), patch.object(subject, "_check_edge") as check:
            result = self.start(engine)
            check.assert_called_once()
        self.assertEqual(result["status"], "started_unverified_pilot")
        self.assertEqual(result["url"], "https://127.0.0.1:43210/")
        config = self.root / self.attempt / "preview" / "compose.json"
        self.assertEqual(config.stat().st_mode & 0o777, 0o600)
        up, = (args for args, _ in engine.commands if "up" in args)
        self.assertIn("--no-build", up)
        self.assertEqual(up[up.index("--pull") + 1], "never")
        self.assertEqual(subject.stop(state=self.root, source_commit=self.commit,
                                      attempt=self.attempt, engine=engine)["status"], "stopped")
        self.assertFalse(engine.running)


if __name__ == "__main__":
    unittest.main()
