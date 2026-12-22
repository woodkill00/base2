import unittest
from attempt_budget import Attempt


class TestBudget(unittest.TestCase):
    def setUp(self):
        self.now = 145
        self.a = Attempt(total=360, reserve=60, cleanup=20, started=100, clock=lambda: self.now)

    def test_setup_is_charged_and_no_lane_displaces_reserve(self):
        self.now = 380
        ran = []
        self.assertEqual(self.a.run("workspace", 21, ran.append)["result"], "incomplete-budget")
        self.assertEqual(ran, [])
        self.assertEqual(self.a.run("media", 20, lambda cap: ran.append(cap) or 0)["exit"], 0)
        self.assertEqual(ran, [20])

    def test_timeout_not_pixel_failure(self):
        def launch(_):
            raise TimeoutError
        self.assertEqual(self.a.run("workspace", 20, launch)["result"], "incomplete-timeout")

    def test_native_outcomes_survive_persistence_error_and_cleanup_runs(self):
        self.a.run("workspace", 50, lambda _: 23)
        self.a.run("media", 50, lambda _: 0)
        self.now = 400
        def writer(rows, cap):
            self.assertEqual(cap, 40)
            rows.clear()
            self.now += cap
            raise OSError
        cleaned = []
        result = self.a.finalize(writer, cleaned.append)
        self.assertEqual([r["exit"] for r in result["lanes"]], [23, 0])
        self.assertEqual(result["evidence"], "incomplete-write")
        self.assertEqual(cleaned, [20])

    def test_exhaustion_skips_writer_and_cleanup(self):
        self.now = 460
        def uncalled(*_):
            self.fail("called after deadline")
        result = self.a.finalize(uncalled, uncalled)
        self.assertEqual(result["evidence"], "incomplete-budget")
        self.assertEqual(result["cleanup"], "incomplete-budget")
        with self.assertRaises(ValueError):
            self.a.run("too-late", 1, uncalled)


if __name__ == "__main__":
    unittest.main()
