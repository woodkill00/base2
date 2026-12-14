"""Offline security workflow controls. Never contact Docker or GitHub."""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
import media_bundle as media


class MediaReuse(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.output = self.root / "output"
        self.source = "a" * 40
        self.tree = "b" * 40
        self.repo = "woodkill00/base2"
        self.run = dict(id=52, event="push", head_branch="main", path=media.WORKFLOW,
                        conclusion="success", head_repository=dict(full_name=self.repo),
                        repository=dict(full_name=self.repo), head_sha=self.source, run_attempt=1)
        self.items = []
        self.ids = ["sha256:" + char * 64 for char in "ab"]
        self.calls = []
        self.app = b"api/Dockerfile.media-inspector-alpine"
        self.context = b"".join(name.encode() + b"/source" for name in media.INPUTS)
        patches = [
            patch.dict(os.environ, GITHUB_OUTPUT=str(self.output), GITHUB_RUN_ID="52",
                       GITHUB_EVENT_NAME="push", GITHUB_REF="refs/heads/main",
                       GITHUB_RUN_ATTEMPT="1", GITHUB_REPOSITORY=self.repo, GITHUB_SHA=self.source),
            patch.multiple(media, ROOT=self.root, INDEX=self.root / "media-index.json",
                           BUNDLE=self.root / "media.zip", command=self.command, metadata=self.metadata),
            patch.object(media, "subprocess", Popen=self.process, SubprocessError=subprocess.SubprocessError),
        ]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)

    def command(self, *argv):
        if argv[:2] == ("git", "status"):
            return b""
        if argv[:2] == ("git", "ls-tree"):
            return self.app if argv[-1] == "api" else self.context
        if argv[:2] == ("git", "rev-parse"):
            return (self.source if argv[-1] == "HEAD" else self.tree).encode()
        if argv[:3] == ("docker", "image", "inspect"):
            return self.ids[media.TAGS.index(argv[-1])].encode()
        if argv[0] == "gh":
            return self.raw
        self.assertEqual(argv[0], "docker")
        return b"fixture-version"

    def metadata(self, path):
        if path.startswith("actions/artifacts?"):
            return dict(artifacts=self.items)
        if path == "actions/runs/52":
            return self.run
        if path.startswith("compare/"):
            return {"status": "ahead"}
        self.assertEqual(path, "git/commits/" + self.source)
        return {"tree": {"sha": self.tree}}

    def process(self, argv, **kwargs):
        self.assertIn(argv[:2], (["docker", "save"], ["docker", "load"]))
        self.calls.append(argv[1])
        from unittest.mock import MagicMock
        proc = MagicMock()
        proc.__enter__.return_value = proc
        proc.stdout = io.BytesIO(b"fixture image bytes")
        proc.stdin = io.BytesIO()
        proc.wait.return_value = 0
        return proc

    def outputs(self):
        return dict(line.split("=", 1) for line in self.output.read_text().splitlines())

    def seed(self):
        media.main("lookup")
        self.assertNotIn("cache", self.outputs())
        for path in media.files().values():
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(b"fixture")
        media.main("pack")
        for path in media.files().values():
            path.unlink()
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as stream:
            stream.write(media.INDEX, media.INDEX.name)
        self.raw = archive.getvalue()
        self.items.append(dict(id=1, name=self.outputs()["name"], expired=False,
                               workflow_run=dict(head_branch="main", id=52, head_sha=self.source),
                               size_in_bytes=len(self.raw), digest=media.digest(self.raw)))
        self.cache = self.outputs()["cache"]
        media.INDEX.unlink()
        self.output.unlink()
        os.environ.update(GITHUB_EVENT_NAME="pull_request", GITHUB_SHA="c"*40)

    def lookup(self):
        media.main("lookup")
        self.assertEqual(self.outputs()["cache"], self.cache)
        os.environ["INDEX_DIGEST"] = self.outputs()["index"]

    def test_cold_then_warm_unrelated_revision(self):
        self.seed()
        self.lookup()
        media.main("restore")
        self.assertEqual(self.calls, ["save", "load"])
        self.assertEqual(self.outputs()["images"], "verified")
        self.assertEqual(media.files()["ffmpeg"].read_bytes(), b"fixture")
        with self.assertRaises(ValueError):
            media.main("pack")

    def test_app_change_restores_native_only(self):
        self.seed()
        self.app += b"changed inspector source"
        self.lookup()
        media.main("restore")
        self.assertEqual(self.calls, ["save"])
        self.assertNotIn("images", self.outputs())
        self.assertEqual(media.files()["ffmpeg"].read_bytes(), b"fixture")

    def test_logging_id_and_recipe_changes(self):
        source = Path(media.WORKFLOW).read_text()
        original = media.build_steps(source)
        logged = source.replace("        env:\n          BASE2_FFMPEG_VARIANT",
                                "        id: security5\n        env:\n          BASE2_FFMPEG_VARIANT")
        self.assertNotEqual(source, logged)
        self.assertEqual(original, media.build_steps(logged))
        self.assertNotEqual(original[0], media.build_steps(source.replace('"9.1"', '"9.2"'))[0])
        changed = media.build_steps(source.replace("--target media-inspector-production", "--build-arg A=B"))
        self.assertEqual(original[0], changed[0])
        self.assertNotEqual(original[1], changed[1])

    def test_modified_context(self):
        self.seed()
        self.context += b"changed-lock"
        media.main("lookup")
        self.assertNotIn("cache", self.outputs())

    def test_untrusted_failed_or_expired(self):
        self.seed()
        for key, value in [("event", "pull_request"), ("head_branch", "other"),
                           ("path", "other"), ("conclusion", "failure"),
                           ("head_repository", {"full_name": "other"})]:
            with patch.dict(self.run, {key: value}):
                self.assertIsNone(media.lookup(media.fingerprint()))
        self.items[0]["expired"] = True
        self.assertIsNone(media.lookup(media.fingerprint()))

    def test_corrupt_index(self):
        self.seed()
        self.raw += b"private-marker"
        with patch("sys.stdout", new_callable=io.StringIO) as log:
            media.main("lookup")
            self.assertNotIn("private-marker", log.getvalue())
        self.assertNotIn("cache", self.outputs())

    def test_corrupt_bundle_fails_before_load(self):
        self.seed()
        self.lookup()
        media.BUNDLE.write_bytes(b"wrong")
        with self.assertRaisesRegex(ValueError, "digest-mismatch"):
            media.main("restore")
        self.assertEqual(self.calls, ["save"])

    def test_wrong_loaded_identity(self):
        self.seed()
        self.lookup()
        self.ids.reverse()
        with self.assertRaises(ValueError):
            media.main("restore")

    def test_index_conflict(self):
        self.seed()
        self.lookup()
        media.INDEX.write_text("{}")
        with self.assertRaises(ValueError):
            media.main("restore")
        self.assertEqual(self.calls, ["save"])

    def test_smoke_failure_propagates(self):
        import yaml
        steps = yaml.safe_load(Path(media.WORKFLOW).read_text())["jobs"]["sbom-scan"]["steps"]
        smoke = next(step["run"] for step in steps
                     if step.get("name") == "Exercise hardened media inspector supervisor")
        result = subprocess.run(["/bin/bash", "-e", "-c", "docker() { return 42; }\n" + smoke],
                                cwd=self.root, timeout=3, env={"PATH": str(self.root), "ACCEPTANCE_ID": "fixture"})
        self.assertEqual(result.returncode, 42)

    def test_grype_step_exit_routing(self):
        import yaml
        text = (Path(__file__).resolve().parents[2] / media.WORKFLOW).read_text()
        steps = yaml.safe_load(text)["jobs"]["sbom-scan"]["steps"]
        scan = next(step["run"] for step in steps if step.get("id") == "inspector-grype")
        tool = self.root / "base2-media-grype/grype"
        tool.parent.mkdir()
        tool.write_text('#!/bin/sh\nexit "$FIXTURE_STATUS"\n')
        tool.chmod(0o700)
        for status in (0, 2, 1, 127):
            result = subprocess.run(["bash", "-e", "-c", scan], cwd=self.root, timeout=3,
                                    env={"RUNNER_TEMP": str(self.root), "GITHUB_OUTPUT": str(self.output),
                                         "FIXTURE_STATUS": str(status)})
            self.assertEqual(result.returncode, 0 if status in (0, 2) else status)
            self.assertEqual(self.outputs()["raw_exit"], str(status))

    def test_workflow_policy(self):
        import yaml
        import validate_ci_policy
        root = Path(__file__).resolve().parents[2]
        text = (root / media.WORKFLOW).read_text()
        policy = json.loads((root / "scripts/config/ci-policy.json").read_text())
        self.assertEqual([], validate_ci_policy.scan_workflow(
            "security.yml", text, policy["requiredPullRequestWorkflows"]["security.yml"],
            policy["diagnosticCleanupMarker"]))
        job = yaml.safe_load(text)["jobs"]["sbom-scan"]
        self.assertEqual(job["permissions"], {"contents": "read", "actions": "read"})
        steps = job["steps"]
        pack = next(step for step in steps if step.get("id") == "media-pack")
        self.assertIn("success()", pack["if"])
        self.assertIn("refs/heads/main", pack["if"])
        for title in ("Bind the FFmpeg runtime verdict to its exact binaries",
                      "Exercise hardened media inspector supervisor",
                      "Exercise fresh-volume two-UID spool lifecycle",
                      "Scan media inspector image",
                      "Enforce inspector security threshold with reviewed temporary exceptions"):
            step = next(step for step in steps if step.get("name") == title)
            self.assertLess(steps.index(step), steps.index(pack))
            self.assertNotIn("cache-hit", step.get("if", ""))
            self.assertNotIn("continue-on-error", step)
