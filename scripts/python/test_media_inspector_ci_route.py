"""Configuration-only route tests using actual synthetic Git commit/merge objects."""
import copy
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

import media_inspector_ci_route as guard


class Route(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(TemporaryDirectory(prefix="media-route-test-")))
        self.repo = self.work / "repo"
        self.repo.mkdir()
        self.git("init", "-b", "main")
        self.git("config", "user.name", "Synthetic CI")
        self.git("config", "user.email", "synthetic@example.test")
        self.commit("shared.txt")
        self.git("checkout", "-b", guard.BRANCH)
        self.head = self.commit("head.txt")
        self.git("checkout", "main")
        self.base = self.commit("base.txt")
        self.git("merge", "--no-ff", "--no-edit", guard.BRANCH)
        self.integration = self.git("rev-parse", "HEAD")
        self.tree = self.git("rev-parse", "HEAD^{tree}")
        self.temp = self.work / "runner-temp"
        self.temp.mkdir()
        self.event_path = self.work / "event.json"
        self.output = self.work / "output"
        self.output.touch()
        self.env = {
            "GITHUB_ACTIONS": "true", "GITHUB_EVENT_NAME": "pull_request",
            "GITHUB_REPOSITORY": guard.REPO, "GITHUB_REF": "refs/pull/17/merge",
            "GITHUB_SHA": self.integration, "GITHUB_HEAD_REF": guard.BRANCH,
            "GITHUB_BASE_REF": "main", "GITHUB_EVENT_PATH": str(self.event_path),
            "GITHUB_RUN_ID": "1", "GITHUB_RUN_ATTEMPT": "1",
            "RUNNER_TEMP": str(self.temp), "GITHUB_OUTPUT": str(self.output),
        }
        self.event = {
            "action": "opened", "number": 17, "repository": {"full_name": guard.REPO},
            "pull_request": {
                "number": 17, "draft": False,
                "head": {"sha": self.head, "ref": guard.BRANCH, "repo": {"full_name": guard.REPO}},
                "base": {"sha": self.base, "ref": "main", "repo": {"full_name": guard.REPO}},
            },
        }

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.repo), *args], capture_output=True,
                              text=True, check=True, timeout=10).stdout.strip()

    def commit(self, file):
        (self.repo / file).write_text(file + "\n")
        self.git("add", file)
        self.git("commit", "-m", file)
        return self.git("rev-parse", "HEAD")

    def write_event(self, event=None):
        self.event_path.write_text(json.dumps(self.event if event is None else event))

    def selected(self, env=None, event=None):
        self.write_event(event)
        return guard.route(self.repo, self.env if env is None else env)

    def assert_rejected(self, env=None, event=None, reason=None):
        self.write_event(event)
        with self.assertRaises(guard.RouteFailure) as failure:
            guard.route(self.repo, self.env if env is None else env)
        if reason:
            self.assertEqual(str(failure.exception), reason)

    def test_non_draft_main_pr_exact_integration(self):
        row = self.selected()
        self.assertEqual(row["profile"], "mediainfo")
        self.assertEqual((row["sourceCommit"], row["sourceTree"], row["headCommit"], row["baseCommit"]),
                         (self.integration, self.tree, self.head, self.base))
        self.assertTrue(row["requiredReleasePath"])
        self.assertEqual(row["proofKind"], "configuration_only")

    def test_ready_event_and_draft_never_claim_full_release(self):
        self.event["action"] = "ready_for_review"
        self.assertTrue(self.selected()["requiredReleasePath"])
        self.event["action"] = "opened"
        self.event["pull_request"]["draft"] = True
        row = self.selected()
        self.assertEqual(row["profile"], "mediainfo")
        self.assertFalse(row["requiredReleasePath"])

    def test_exact_push_and_ordinary_pushes(self):
        self.git("checkout", "--detach", self.head)
        for branch, profile in [(guard.BRANCH, "mediainfo"), ("main", "ffmpeg"), ("other", "ffmpeg")]:
            with self.subTest(branch=branch):
                ref = "refs/heads/" + branch
                env = dict(self.env, GITHUB_EVENT_NAME="push", GITHUB_REF=ref, GITHUB_SHA=self.head)
                event = {"repository": {"full_name": guard.REPO}, "ref": ref,
                         "after": self.head, "deleted": False}
                row = self.selected(env, event)
                self.assertEqual(row["profile"], profile)
                self.assertFalse(row["requiredReleasePath"])

    def test_fork_and_unrelated_pr_never_select_mediainfo(self):
        event = copy.deepcopy(self.event)
        event["pull_request"]["head"]["repo"]["full_name"] = "fork/base2"
        self.assertEqual(self.selected(event=event)["profile"], "ffmpeg")
        event = copy.deepcopy(self.event)
        event["pull_request"]["head"]["ref"] = "unrelated"
        self.assertEqual(self.selected(dict(self.env, GITHUB_HEAD_REF="unrelated"),event)["profile"],"ffmpeg")

    def test_same_repo_wrong_base_fails(self):
        event = copy.deepcopy(self.event)
        event["pull_request"]["base"]["ref"] = "dev"
        self.assert_rejected(dict(self.env,GITHUB_BASE_REF="dev"),event,"route-mediainfo-target")

    def test_head_base_order_and_parent_mismatch(self):
        for field, value in [("head", "f"*40), ("base","e"*40)]:
            event = copy.deepcopy(self.event)
            event["pull_request"][field]["sha"] = value
            self.assert_rejected(event=event,reason="route-pr-parents")
        event = copy.deepcopy(self.event)
        event["pull_request"]["head"]["sha"],event["pull_request"]["base"]["sha"] = self.base,self.head
        self.assert_rejected(event=event,reason="route-pr-parents")

    def test_wrong_event_env_or_checkout_fails_closed(self):
        for key,value,reason in [
            ("GITHUB_REF","refs/pull/18/merge","route-pr-ref"),
            ("GITHUB_REF","refs/pull/17/head","route-pr-ref"),
            ("GITHUB_HEAD_REF","other","route-pr-identity"),
            ("GITHUB_BASE_REF","dev","route-pr-identity"),
            ("GITHUB_SHA",self.head,"route-checkout-source"),
            ("GITHUB_RUN_ATTEMPT","0","route-env-identity"),
            ("GITHUB_ACTIONS","false","route-not-actions"),
        ]:
            with self.subTest(key=key,value=value):
                self.assert_rejected(dict(self.env,**{key:value}),reason=reason)
        event = copy.deepcopy(self.event)
        event["repository"]["full_name"] = "fork/base2"
        self.assert_rejected(event=event,reason="route-event-repository")
        event = copy.deepcopy(self.event)
        event["pull_request"]["base"]["repo"]["full_name"] = "fork/base2"
        self.assert_rejected(event=event,reason="route-pr-identity")

    def test_push_identity_deleted_or_wrong_after(self):
        self.git("checkout","--detach",self.head)
        env=dict(self.env,GITHUB_EVENT_NAME="push",GITHUB_REF=guard.PUSH_REF,GITHUB_SHA=self.head)
        raw={"repository":{"full_name":guard.REPO},"ref":guard.PUSH_REF,"after":self.head,"deleted":False}
        for update in [{"after":"f"*40},{"deleted":True},{"ref":"refs/heads/main"}]:
            self.assert_rejected(env,{**raw,**update},"route-push-identity")

    def test_schedule_and_unregistered_merge_group(self):
        row=self.selected(dict(self.env,GITHUB_EVENT_NAME="schedule",GITHUB_REF="refs/heads/main"))
        self.assertEqual(row["profile"],"ffmpeg")
        self.assert_rejected(dict(self.env,GITHUB_EVENT_NAME="merge_group",
                                  GITHUB_REF="refs/heads/gh-readonly-queue/main/pr-17"),
                             reason="route-unsupported-event")

    def test_receipt_binding_and_tamper(self):
        self.write_event()
        row=guard.run("select",self.repo,self.env)
        self.assertEqual(self.output.read_text(),"profile=mediainfo\n")
        image="sha256:"+"a"*64
        guard.run("require",self.repo,self.env)
        guard.run("bind-image",self.repo,self.env,image)
        guard.run("require",self.repo,self.env,image)
        with self.assertRaisesRegex(guard.RouteFailure,"route-receipt-mismatch"):
            guard.run("require",self.repo,self.env,"sha256:"+"b"*64)
        with self.assertRaisesRegex(guard.RouteFailure,"route-receipt-mismatch"):
            guard.run("require",self.repo,dict(self.env,GITHUB_RUN_ATTEMPT="2"))
        # Python's bool/int equality must not accept a changed typed receipt.
        path=self.temp/guard.ROUTE_FILE
        path.write_text(json.dumps({**row,"draft":0}))
        with self.assertRaisesRegex(guard.RouteFailure,"route-receipt-mismatch"):
            guard.run("require",self.repo,self.env)

    def test_dirty_source_select_and_ffmpeg_require_fail(self):
        self.write_event()
        (self.repo/"dirty").write_text("test\n")
        with self.assertRaisesRegex(guard.RouteFailure,"route-dirty-checkout"):
            guard.run("select",self.repo,self.env)
        self.assertFalse((self.temp/guard.ROUTE_FILE).exists())
        env=dict(self.env,GITHUB_EVENT_NAME="schedule",GITHUB_REF="refs/heads/main")
        with self.assertRaisesRegex(guard.RouteFailure,"route-mediainfo-required"):
            guard.run("require",self.repo,env)

    def test_duplicate_event_key(self):
        self.event_path.write_text('{"number":1,"number":2}')
        with self.assertRaisesRegex(guard.RouteFailure,"route-json-duplicate"):
            guard.route(self.repo,self.env)

    def test_definitions_prepare_rejects_unregistered_route_before_docker(self):
        script = Path(__file__).resolve().parents[1]/"bash"/"e2e-mediainfo-definitions.sh"
        fake_bin = self.work/"bin"
        fake_bin.mkdir()
        calls = self.work/"docker-calls"
        docker = fake_bin/"docker"
        docker.write_text("#!/bin/sh\nprintf '%s\\n' \"$*\" >> \"$BASE2_TEST_CALLS\"\nexit 42\n")
        docker.chmod(0o700)
        env = dict(os.environ)
        env.update(self.env)
        env.update(GITHUB_EVENT_NAME="merge_group", BASE2_TEST_CALLS=str(calls),
                   PATH=str(fake_bin)+":"+os.environ["PATH"])
        result = subprocess.run(["bash",str(script),"prepare"],env=env,capture_output=True,text=True,timeout=10)
        self.assertEqual(result.returncode,2)
        self.assertIn("route-unsupported-event",result.stderr)
        self.assertFalse(calls.exists())

    def test_failed_route_cleanup_only_owned_attempt_resources_stays_red(self):
        script = Path(__file__).resolve().parents[1]/"bash"/"e2e-mediainfo-definitions.sh"
        fake_bin = self.work/"bin"
        fake_bin.mkdir()
        calls = self.work/"docker-calls"
        docker = fake_bin/"docker"
        docker.write_text("""#!/bin/sh
printf '%s\\n' "$*" >> "$BASE2_TEST_CALLS"
case "$1 $2" in
  "container inspect"|"network inspect") exit 42 ;;
  "volume inspect") printf '1-1\\n' ;;
  "volume rm") ;;
  *) exit 42 ;;
esac
""")
        docker.chmod(0o700)
        env = dict(os.environ)
        env.update(self.env)
        env.update(GITHUB_EVENT_NAME="merge_group", BASE2_TEST_CALLS=str(calls),
                   PATH=str(fake_bin)+":"+os.environ["PATH"])
        out = self.temp/"base2-media-http-definitions"
        out.mkdir()
        (out/"owned-volume").write_text("another-lease\n")
        mismatch = subprocess.run(["bash",str(script),"cleanup"],env=env,capture_output=True,text=True,timeout=10)
        self.assertEqual(mismatch.returncode,2)
        self.assertFalse(calls.exists())
        (out/"owned-volume").write_text("1-1\n")
        owned = subprocess.run(["bash",str(script),"cleanup"],env=env,capture_output=True,text=True,timeout=10)
        self.assertEqual(owned.returncode,2)
        self.assertIn("volume rm base2-media-defs-1-1-db",calls.read_text())
        self.assertNotIn("container rm",calls.read_text())
        self.assertNotIn("network rm",calls.read_text())
        self.assertEqual(json.loads((out/"cleanup.json").read_text())["exitCode"],0)

    def test_depth_two_integration_checkout_preserves_exact_parent_objects(self):
        # Local file transport only: emulate the proposed checkout depth without GitHub.
        shallow=self.work/"shallow"
        subprocess.run(["git","clone","--quiet","--depth","2",self.repo.as_uri(),str(shallow)],
                       capture_output=True,text=True,check=True,timeout=10)
        self.write_event()
        self.assertEqual(guard.route(shallow,self.env)["sourceTree"],self.tree)


if __name__ == "__main__":
    unittest.main()
