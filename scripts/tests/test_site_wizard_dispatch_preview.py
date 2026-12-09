"""Real generated child and dispatcher, with only the unavailable runtime mocked."""

import subprocess
import unittest
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch
from uuid import uuid4

from scripts.python import site_wizard_dispatch as dispatch
from scripts.python import site_wizard_dispatch_preview as bridge
from scripts.python import site_wizard_preview as preview
from scripts.python.site_wizard_runner import execute_generation


class DispatchPreviewTests(unittest.TestCase):
    def setUp(self):
        manager = TemporaryDirectory()
        self.addCleanup(manager.cleanup)
        self.state = Path(manager.name).resolve()
        self.attempt = uuid4()
        self.commit = subprocess.check_output(["git", "rev-parse", "HEAD"]).decode().strip()
        self.payload = {
            "attempt_id": str(self.attempt), "profile_id": "native-opt-in", "name": "Pilot Studio",
            "description": "Synthetic local pilot studio fixture.", "theme": "obsidian", "modules": [],
        }
        self.claim = {"attempt_id": str(self.attempt), "source_commit": self.commit,
                      "revision": 2, "runner_input": self.payload}
        self.connection = MagicMock()
        self.cursor = self.connection.cursor.return_value.__enter__.return_value
        self.emit = MagicMock()
        self.pilot = bridge.Pilot(self.state, {})
        self.init_patch = ExitStack()
        self.addCleanup(self.init_patch.close)
        for target in ("verify_checkout", "preview.LocalEngine", "native.validate_bases",
                       "native.build_child", "preview.start", "preview.stop", "time.sleep"):
            mocked = self.init_patch.enter_context(patch.object(
                bridge if "." not in target else getattr(bridge, target.split(".")[0]),
                target.rsplit(".", 1)[-1],
            ))
            self.__dict__[target.rsplit(".", 1)[-1]] = mocked
        self.start.return_value = {
            "status": "started_unverified_pilot", "attempt_id": str(self.attempt),
            "profile_id": self.payload["profile_id"], "url": "https://127.0.0.1:40781/",
        }

    def run_bound(self, *decisions, generator=execute_generation):
        self.cursor.fetchone.side_effect = [[self.claim], [True], *([value] for value in decisions)]
        return dispatch.run_one(
            self.connection, site="pilot-site", attempt_id=self.attempt,
            source_commit=self.commit, state_root=self.state, pilot=self.pilot,
            emit=self.emit, generator=generator,
        )

    def test_real_artifact_can_reach_guarded_start_then_serve_and_stop(self):
        with patch.object(bridge.time, "monotonic", side_effect=[0, 0, preview.MAX_PILOT_SECONDS + 1]):
            result = self.run_bound(True, True, True, True)
        self.start.assert_called_once()
        self.stop.assert_called_once()
        self.assertIs(self.emit.call_args.args[0]["previewReady"], True)
        self.assertEqual(self.emit.call_args.args[0]["previewUrl"], "https://127.0.0.1:40781/")
        self.assertEqual(result["previewStatus"], "stopped")
        self.assertNotIn("previewUrl", result)
        checks = [call for call in self.cursor.execute.call_args_list
                  if "base2_wizard_preview_allowed" in call.args[0]]
        self.assertEqual(len(checks), 4)
        for call in checks:
            self.assertEqual(call.args[1], ("pilot-site", self.commit, str(self.attempt), 3, "native-opt-in"))

    def test_no_authority_stops_before_local_build(self):
        with self.assertRaisesRegex(preview.PreviewError, "not_admitted"):
            self.run_bound(False)
        self.build_child.assert_not_called()
        self.start.assert_not_called()
        self.emit.assert_not_called()

    def test_revoked_during_build_does_not_start(self):
        with self.assertRaisesRegex(preview.PreviewError, "not_admitted"):
            self.run_bound(True, False)
        self.start.assert_not_called()
        self.emit.assert_not_called()

    def test_revoked_during_start_stops_without_disclosing_endpoint(self):
        with self.assertRaisesRegex(preview.PreviewError, "not_admitted"):
            self.run_bound(True, True, False)
        self.stop.assert_called_once()
        self.emit.assert_not_called()

    def test_revoked_after_ready_stops_with_no_further_endpoint(self):
        with self.assertRaisesRegex(preview.PreviewError, "not_admitted"):
            self.run_bound(True, True, True, False)
        self.stop.assert_called_once()
        self.emit.assert_called_once()

    def test_foreign_preview_receipt_is_rejected(self):
        self.start.return_value["url"] = "https://example.test:40781/"
        with self.assertRaisesRegex(preview.PreviewError, "binding_invalid"):
            self.run_bound(True, True)
        self.stop.assert_called_once()
        self.emit.assert_not_called()

    def test_runner_summary_without_local_receipt_does_not_launch(self):
        def forge(*args, **kwargs):
            return {"status": "generated", "stage": "complete", "attempt_id": str(self.attempt),
                    "source_commit": self.commit, "source_tree": "b" * 40,
                    "error_code": None, "child_id": "base2-child-native-opt-in"}

        with self.assertRaisesRegex(ValueError, "unsafe_state_directory"):
            self.run_bound(True, generator=forge)
        self.start.assert_not_called()
        self.emit.assert_not_called()

    def test_another_child_cannot_make_a_healthy_receipt(self):
        self.start.return_value["profile_id"] = "different-child"
        with self.assertRaisesRegex(preview.PreviewError, "binding_invalid"):
            self.run_bound(True, True)
        self.stop.assert_called_once()
        self.emit.assert_not_called()

    def test_authority_check_failure_after_start_closes_preview(self):
        with self.assertRaisesRegex(RuntimeError, "connection unavailable"):
            decisions = [True, True, False]

            def probe(statement, *args):
                if "base2_wizard_preview_allowed" in statement and not decisions.pop(0):
                    raise RuntimeError("connection unavailable")

            self.cursor.execute.side_effect = probe
            self.run_bound(True, True)
        self.stop.assert_called_once()
        self.emit.assert_not_called()
