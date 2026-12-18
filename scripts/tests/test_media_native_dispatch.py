"""Offline regressions for the required Media-only launch seam."""
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.python import run_complete_gate as gate


class MediaNativeDispatchTests(unittest.TestCase):
    def setUp(self):
        self.argv = list(gate.MEDIA_VISUAL_MANIFEST_ARGV)
        self.media = gate.MEDIA_VISUAL_CHECK_ID

    def test_default_and_other_checks_retain_manifest_command(self):
        self.assertIs(gate._media_visual_launch_command(self.media, self.argv, ""), self.argv)
        self.assertIs(gate._media_visual_launch_command("workspace-visual-release", self.argv, "1"), self.argv)

    def test_launcher_gets_exact_manifest_argv(self):
        with patch.object(gate, "_approved_media_launcher", return_value=True), patch.object(gate.os, "geteuid", return_value=1001):
            self.assertEqual(gate._media_visual_launch_command(self.media, self.argv, "1"),
                             [str(gate.MEDIA_VISUAL_LAUNCHER), "--", *self.argv])

    def test_invalid_mode_and_command_do_not_launch(self):
        with self.assertRaisesRegex(OSError, "mode-invalid"):
            gate._media_visual_launch_command(self.media, self.argv, "skip")
        with self.assertRaisesRegex(OSError, "unexpected-command"):
            gate._media_visual_launch_command(self.media, [*self.argv, "--skip"], "1")

    def test_missing_launcher_and_root_caller_do_not_fall_back(self):
        with patch.object(gate, "_approved_media_launcher", return_value=False):
            with self.assertRaisesRegex(OSError, "unavailable-or-untrusted"):
                gate._media_visual_launch_command(self.media, self.argv, "1")
        with patch.object(gate, "_approved_media_launcher", return_value=True), patch.object(gate.os, "geteuid", return_value=0):
            with self.assertRaisesRegex(OSError, "unprivileged-caller"):
                gate._media_visual_launch_command(self.media, self.argv, "1")

    def test_inherited_endpoint_does_not_reach_any_check(self):
        calls = []
        def run(command, **kwargs):
            calls.append((command, kwargs["env"].copy()))
            return subprocess.CompletedProcess(command, 0, stdout="")
        items = [
            {"id": "workspace-visual-release", "required": True, "dependsOn": [],
             "requiredTools": [], "command": ["npm", "run", "test:workspace-release"], "timeoutSeconds": 15},
            {"id": self.media, "required": True, "dependsOn": [],
             "requiredTools": [], "command": self.argv, "timeoutSeconds": 15},
        ]
        environment = {"CI": "1", "PW_TEST_CONNECT_WS_ENDPOINT": "ws://localhost/leak",
                       gate.MEDIA_VISUAL_REQUIRED_ENV: "1"}
        with patch.object(gate, "_approved_media_launcher", return_value=True), patch.object(gate.os, "geteuid", return_value=1001), patch.object(gate.subprocess, "run", side_effect=run), patch.object(gate, "private_write", return_value=("x", 0)), patch.object(gate, "private_atomic_json"), patch.object(gate, "validate_gate_evidence"):
            result = gate._run_gate({"checks": items}, Path("/fixture"), Path("/evidence"), 0, source_commit="fake", environment=environment)
        self.assertEqual(result["overallStatus"], "passed")
        self.assertEqual([command[0] for command, _ in calls], ["npm", str(gate.MEDIA_VISUAL_LAUNCHER)])
        for _, env in calls:
            self.assertNotIn("PW_TEST_CONNECT_WS_ENDPOINT", env)
            self.assertNotIn(gate.MEDIA_VISUAL_REQUIRED_ENV, env)
            self.assertEqual(env["CI"], "1")
