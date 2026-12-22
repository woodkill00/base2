from copy import deepcopy
from hashlib import sha256
import json
import unittest

from media_reference_review_plan import json_sha, make_proposal


class ReferenceProposalTests(unittest.TestCase):
    def fixture(self):
        identity = dict(sourceCommit="1"*40, sourceTree="2"*40, runId="123", attempt="1")
        b = dict(project="chromium-landscape-touch", state="media-library", test="media release",
                 route="/media", target="scrollport", routeStateHash="3"*64, environmentHash="4"*64,
                 fixtureVersion="media-v1", dependencyHash="5"*64, geometryVersion=1,
                 pixelPolicy={"threshold": 0.2, "maxDiffPixelRatio": 0.01}, schedule=[{"offset": 474}])
        a = dict(b, environmentHash="6"*64, dependencyHash="7"*64)
        image = "sequence-media-library-003.png"
        raw = json.dumps({"schemaVersion": 1, "binding": b, "images": [{"name": image, "sha256": "8"*64}]}).encode()
        native = dict(reference="e2e/media/media-release.spec.ts-snapshots/sequence-media-library-chromium-landscape-touch-linux.json",
                      referenceManifestSha256=sha256(raw).hexdigest(), caseId="media-library",
                      project=b["project"], environmentHash=a["environmentHash"], dependencyHash=a["dependencyHash"],
                      differingFields=["dependencyHash", "environmentHash"], actualBindingSha256=json_sha(a),
                      scheduleSha256=json_sha(a["schedule"]), frames=[{"label": "003", "actualSha256": "9"*64}])
        return dict(identity=dict(identity), evidence_identity=dict(identity), pixel_identity=dict(identity),
                    original_bytes=raw, native=native, pixel_frames=[
                        {"label": "003", "actualSha256": "9"*64, "referenceSha256": "8"*64, "passed": True}])

    def test_unmodified_frame_only_changes_fingerprints(self):
        p = make_proposal(**self.fixture())
        self.assertTrue(p["approvalRequired"])
        self.assertEqual(p["kind"], "unsigned-media-reference-proposal")
        self.assertEqual(p["changedFrames"], [])
        self.assertNotIn("review", p)

    def test_one_exact_approved_replacement(self):
        f = self.fixture()
        f["pixel_frames"][0]["referenceSha256"] = "a"*64
        f["approved_change"] = dict(project="chromium-landscape-touch", state="media-library", label="003",
                                    beforeSha256="8"*64, afterSha256="a"*64)
        p = make_proposal(**f)
        self.assertEqual(p["changedFrames"], ["003"])
        self.assertEqual(p["images"][0]["sha256"], "a"*64)
        bad = deepcopy(f);bad["approved_change"]["afterSha256"] = "b"*64
        with self.assertRaisesRegex(ValueError, "unapproved"):
            make_proposal(**bad)

    def test_fail_closed_for_stale_run_geometry_or_tampered_evidence(self):
        for mutate in [
            lambda x: x["pixel_identity"].update(attempt="2"),
            lambda x: x["native"].update(differingFields=["schedule"]),
            lambda x: x["native"].update(scheduleSha256="a"*64),
            lambda x: x["native"].update(actualBindingSha256="a"*64),
            lambda x: x["native"].update(referenceManifestSha256="a"*64),
            lambda x: x["native"]["frames"][0].update(actualSha256="a"*64),
            lambda x: x["pixel_frames"][0].update(passed=False),
            lambda x: x["pixel_frames"][0].update(referenceSha256="a"*64),
            lambda x: x["pixel_frames"].append(x["pixel_frames"][0]),
        ]:
            f = self.fixture()
            mutate(f)
            with self.assertRaises(ValueError):
                make_proposal(**f)


if __name__ == "__main__":
    unittest.main()
