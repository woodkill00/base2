import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from scripts.python import site_wizard_preview as subject


class DiagnosticsTests(unittest.TestCase):
    def test_docker_errors_expose_only_an_allowlisted_operation_and_reason(self):
        engine = object.__new__(subject.LocalEngine)
        engine.base = ["/usr/bin/docker"]
        engine.env = {}
        failure = subprocess.CalledProcessError(
            15, ["docker", "compose", "sensitive"], stderr="service foo is unhealthy; secret=test",
        )
        with patch.object(subject.subprocess, "run", side_effect=failure):
            with self.assertRaises(subject.EngineError) as error:
                engine.run(["compose", "--env-file", "/dev/null", "--file", "private",
                            "--project-name", "private", "up"])
        self.assertEqual(error.exception.diagnostic, {
            "operation": "compose_up", "reason": "unhealthy", "exit_code": 15,
        })
        self.assertNotIn("secret", str(error.exception))

    def test_timeout_has_no_command_or_partial_output_in_receipt(self):
        engine = object.__new__(subject.LocalEngine)
        engine.base = ["/usr/bin/docker"]
        engine.env = {}
        with patch.object(subject.subprocess, "run", side_effect=subprocess.TimeoutExpired(
                ["docker", "secret"], 10, stderr=b"private")):
            with self.assertRaises(subject.EngineError) as error:
                engine.run(["command-not-allowlisted"])
        self.assertEqual(error.exception.diagnostic, {"operation": "other", "reason": "timeout"})

    def test_snapshot_is_owner_scoped_bounded_and_rejects_unlisted_data(self):
        with tempfile.TemporaryDirectory() as temp:
            engine = Mock()
            engine.run.side_effect = ["owned", "owned", "", "", "", "", "\n".join(map(json.dumps, [
                {"Service": "django", "State": "running", "Health": "unhealthy",
                 "ExitCode": 0, "Command": "DB_PASSWORD=secret"},
                {"Service": "roles", "State": "exited", "ExitCode": 1},
                {"Service": "other", "State": "running"},
                {"Service": "web", "State": "secret", "Health": "secret"},
            ]))]
            result = subject._service_states(engine, Path(temp), "base2w-private", "owner-secret")
            self.assertEqual(result, [
                {"service": "django", "state": "running", "health": "unhealthy", "exit_code": 0},
                {"service": "roles", "state": "exited", "exit_code": 1},
            ])
            self.assertIn("label=dev.base2.preview.attempt=owner-secret", engine.run.call_args_list[1].args[0])
            self.assertNotIn("secret", json.dumps(result))

    def test_snapshot_never_queries_compose_on_ownership_mismatch(self):
        engine = Mock()
        engine.run.side_effect = ["foreign-object", ""]
        self.assertEqual(subject._service_states(engine, Path("/tmp"), "project", "owner"), [])
        self.assertEqual(engine.run.call_count, 2)
