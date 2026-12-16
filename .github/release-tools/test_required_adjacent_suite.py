import json
import runpy
from pathlib import Path
import unittest
from unittest.mock import patch

from scripts.python import run_complete_gate as gate

HERE = Path(__file__).resolve().parent
RUNNER = runpy.run_path(str(HERE / "required-adjacent-runner.py"))
ENV = dict(BASE2_REQUIRED_SOURCE_COMMIT="a"*40, BASE2_REQUIRED_SOURCE_TREE="b"*40,
           GITHUB_ACTIONS="true", RUNNER_ENVIRONMENT="github-hosted", GITHUB_RUN_ID="44", GITHUB_RUN_ATTEMPT="1",
           PW_TEST_CONNECT_WS_ENDPOINT="never-forward", GITHUB_TOKEN="never-forward")


class RequiredAdjacentTest(unittest.TestCase):
    def test_exact_routes_keep_manifest(self):
        manifest = {c["id"]:c["command"] for c in json.loads(
            (HERE.parents[1]/"scripts/config/complete-gate-v1.json").read_text())["checks"]}
        self.assertEqual(len(manifest),134)
        for ident, (suite, argv) in gate.ADJACENT_VISUAL_ROUTES.items():
            self.assertEqual(list(argv),manifest[ident])
            with patch.object(gate,"_approved_media_launcher",return_value=True), patch.object(gate.os,"geteuid",return_value=1001):
                self.assertEqual(gate._adjacent_visual_launch_command(ident,list(argv),"1"),
                                 [str(gate.ADJACENT_VISUAL_LAUNCHER),"--require",suite])
                with self.assertRaisesRegex(OSError,"unexpected-command"):
                    gate._adjacent_visual_launch_command(ident,list(argv)+["--grep=wrong"],"1")
            with patch.object(gate,"_approved_media_launcher",return_value=False):
                with self.assertRaisesRegex(OSError,"unavailable-or-untrusted"):
                    gate._adjacent_visual_launch_command(ident,list(argv),"1")
        for ident, argv in manifest.items():
            if ident not in gate.ADJACENT_VISUAL_ROUTES:
                self.assertIs(gate._adjacent_visual_launch_command(ident,argv,"1"),argv)

    def simulate(self,suite,ticks,exits):
        times=iter(ticks)
        values=iter(exits)
        started=[]
        reports=[]
        def invoke(lane,s,c,env):
            self.assertEqual(env["RUNNER_ENVIRONMENT"],"github-hosted")
            self.assertNotIn("GITHUB_TOKEN",env)
            self.assertNotIn("PW_TEST_CONNECT_WS_ENDPOINT",env)
            started.append((lane,c))
            return next(values)
        code=RUNNER["execute"](suite,ENV,clock=lambda:next(times),invoke=invoke,emit=reports.append)
        self.assertNotIn("never-forward","".join(reports))
        return code,started,[json.loads(x.split(" ",1)[1]) for x in reports]

    def test_refuses_self_hosted_instead_of_launching(self):
        with self.assertRaisesRegex(ValueError,"run-identity-missing"):
            RUNNER["child_environment"](dict(ENV,RUNNER_ENVIRONMENT="self-hosted"),120)

    def test_timeout_does_not_start_later_lane(self):
        status, children, rows=self.simulate("workspace",[0,0,150],[124])
        self.assertEqual((status,children),(124,[("chromium",400)]))
        self.assertEqual(rows[1]["status"],"not-run-after-lane-timeout")

    def test_budget_before_later_lane_is_visible(self):
        status, children, rows=self.simulate("workspace",[0,0,405],[0])
        self.assertEqual((status,children),(124,[("chromium",400)]))
        self.assertEqual(rows[1]["status"],"insufficient-time-after-cleanup-reserve")

    def test_browser_assertion_not_erased_by_other_green(self):
        status, children, rows=self.simulate("journeys",[0,0,190],[1,0])
        self.assertEqual((status,children),(1,[("chromium",340),("firefox-webkit",150)]))
        self.assertEqual([x["status"] for x in rows],["native-lane-rejected","passed"])


if __name__=="__main__":
    unittest.main()
