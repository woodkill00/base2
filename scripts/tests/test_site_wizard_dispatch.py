"""Operator dispatch receipt and narrow connection policy contracts."""
from pathlib import Path
import unittest
from uuid import uuid4
from unittest.mock import MagicMock

from scripts.python.site_wizard_dispatch import DispatchError, local_dsn, run_one


class WizardDispatchTests(unittest.TestCase):
    def config(self):
        return dict(site="pilot-site", attempt_id=uuid4(), source_commit="a" * 40, state_root=Path("/tmp/pilot"))

    def test_connection_allows_only_explicit_loopback(self):
        template = "host={} port=5432 dbname=pilot user=bounded password=test"
        opts = local_dsn(template.format("127.0.0.1"))
        self.assertEqual(opts["dbname"], "pilot")
        self.assertEqual(opts["hostaddr"], "127.0.0.1")
        for dsn in [template.format("192.0.2.99"), "service=remote",
                    template.format("127.0.0.1,192.0.2.1"), template.format("localhost"),
                    template.format("127.0.0.1") + " hostaddr=192.0.2.99"]:
            with self.subTest(dsn), self.assertRaisesRegex(DispatchError, "loopback_database"):
                local_dsn(dsn)

    def test_authority_must_admit_claim_and_finish(self):
        cfg = self.config()
        conn = MagicMock()
        cur = conn.cursor.return_value.__enter__.return_value
        cur.fetchone.return_value = [None]
        gen = MagicMock()
        with self.assertRaisesRegex(DispatchError, "attempt_unavailable"):
            run_one(conn, **cfg, generator=gen)
        gen.assert_not_called()

        aid = str(cfg["attempt_id"])
        child = "pilot-test"
        claimed = {"attempt_id": aid, "source_commit": cfg["source_commit"], "revision": 2,
                   "runner_input": {"attempt_id": aid, "profile_id": child}}
        gen.return_value = {"status": "generated", "stage": "complete", "attempt_id": aid,
                            "source_commit": cfg["source_commit"], "child_id": "base2-child-" + child,
                            "source_tree": "b"*40, "error_code": None}
        cur.fetchone.side_effect = [[claimed], [False]]
        with self.assertRaisesRegex(DispatchError, "no_longer_admitted"):
            run_one(conn, **cfg, generator=gen)
        cur.fetchone.side_effect = [[claimed], [True]]
        receipt = run_one(conn, **cfg, generator=gen)
        self.assertEqual(receipt, {"attemptId": aid, "status": "generated", "previewReady": False})

    def test_unbound_runner_result_cannot_be_generated(self):
        cfg = self.config()
        aid = str(cfg["attempt_id"])
        conn = MagicMock()
        cur = conn.cursor.return_value.__enter__.return_value
        cur.fetchone.side_effect = [[{"attempt_id": aid, "source_commit": cfg["source_commit"], "revision": 2,
                                     "runner_input": {"attempt_id": aid, "profile_id": "pilot-test"}}], [True]]
        result = run_one(conn, **cfg, generator=lambda *_a, **_k: {"status": "generated"})
        self.assertEqual(result["status"], "failed")
