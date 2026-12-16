import importlib.util
from pathlib import Path
import unittest
spec=importlib.util.spec_from_file_location("proof",Path(__file__).with_name("verify-worker-evidence.py"))
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
class WorkerEvidence(unittest.TestCase):
    def test_exact_runner_and_source_are_not_interchangeable(self):
        repo="woodkill00/base2"; kernel="7.0.0-1020-azure"; image="20261129.29.1"
        run=dict(id=10,head_sha="b"*40,run_attempt=1,path=m.CAPTURE_WORKFLOW,event="push",
                 status="completed",head_branch="base2-media-reference-approval",
                 repository=dict(full_name=repo),head_repository=dict(full_name=repo))
        job=dict(id=15,run_id=10,name="browser",status="completed")
        logs=(f"2026-12-16T04:12:17Z runnerImage={image} kernel={kernel}\n"
              '2026-12-16T04:12:18Z {"stage":"protected-source","base":"candidate"}\n'
              '2026-12-16T04:16:15Z {"key":"actual-test-renderer-proof","value":{"exactBrowserProcess":true,"renderer":{"seccomp":2}}}\n').encode()
        base=dict(run=run,job=job,logs=logs,repo=repo,evidence_run=10,evidence_attempt=1,evidence_head="b"*40,
                  evidence_job=15,candidate="candidate",image=image,kernel=kernel)
        self.assertTrue(m.prove(**base))
        self.assertFalse(m.prove(**dict(base,kernel="7.0.0-1018-aws")))
        self.assertFalse(m.prove(**dict(base,candidate="other")))
        self.assertFalse(m.prove(**dict(base,evidence_attempt=2)))
        self.assertFalse(m.prove(**dict(base,logs=logs.replace(b'"seccomp":2',b'"seccomp":0'))))
if __name__=="__main__":
    unittest.main()
