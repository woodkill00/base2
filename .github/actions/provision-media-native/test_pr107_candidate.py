from copy import deepcopy
import unittest

from verify_pr107_candidate import PROFILES, expected, verify


class CandidateAdmission(unittest.TestCase):
    def test_provider_swap_rejected_before_network(self):
        aws, azure = PROFILES
        for run, other in ((aws, azure), (azure, aws)):
            _, registration = expected(run)
            worker, _ = expected(other)
            with self.assertRaisesRegex(ValueError, "candidate-worker-registration-mismatch"):
                verify(worker, registration, api=None, immutable=None, log=None)

    def test_changed_head_or_source_rejected_before_network(self):
        for run in PROFILES:
            worker, registration = expected(run)
            for field in ("approvalHeadSha", "candidateCommit", "bundleSha256", "evidenceHeadSha"):
                altered = deepcopy(registration)
                altered[field] = "0" * len(altered[field])
                with self.assertRaisesRegex(ValueError, "candidate-worker-registration-mismatch"):
                    verify(worker, altered, api=None, immutable=None, log=None)

    def test_waiting_review_stops_before_any_approval_or_capture_access(self):
        for run, p in PROFILES.items():
            calls = []
            path = f".github/workflows/pr107-current-{p['provider']}-media-metadata-review-once.yml"
            def api(stage, _):
                calls.append(stage)
                if stage == "candidate-review-workflow":
                    return dict(id=p["review_workflow"], path=path)
                return dict(id=run, workflow_id=p["review_workflow"], head_sha=p["review_head"],
                            path=path, event="push", head_branch="base2-media-reference-approval",
                            run_attempt=1, status="waiting", conclusion=None,
                            repository=dict(full_name="woodkill00/base2"))
            with self.assertRaisesRegex(ValueError, "candidate-review-awaiting-owner-approval"):
                verify(*expected(run), api=api, immutable=None, log=None)
            self.assertEqual(calls, ["candidate-review-workflow", "candidate-review-run"])
