import unittest
import hashlib
import json
import tempfile
from pathlib import Path
from unittest.mock import Mock, patch

from scripts.python.renew_media_visual_review import (
    REVIEW, SNAPSHOTS, clean_source, renew, validate_results, validate_snapshot_inventory,
)


class MediaReviewRenewalTests(unittest.TestCase):
    def test_complete_matrix_only(self):
        stats = {"expected": 24, "skipped": 12, "unexpected": 0, "flaky": 0}
        validate_results({"stats": stats, "errors": []})
        for key in stats:
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate_results({"stats": {**stats, key: stats[key] + 1}})
        for report in [{}, {"stats": stats, "errors": [{"message": "failure"}]}]:
            with self.assertRaises(ValueError):
                validate_results(report)

    @patch("scripts.python.renew_media_visual_review.git")
    def test_dirty_source_rejected(self, git):
        git.return_value = " M tracked.py"
        with self.assertRaisesRegex(ValueError, "clean_committed"):
            clean_source()

    @patch("scripts.python.renew_media_visual_review.git")
    def test_clean_source_bound(self, git):
        git.side_effect = ["", "a" * 40]
        self.assertEqual(clean_source(), "a" * 40)

    def test_stills_and_sequence_frames_are_accounted_for_separately(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            stills = [f"media-library-capture-{n:02d}-linux.png" for n in range(24)]
            for name in stills:
                (root / name).write_bytes(b"still fixture")
            sha = lambda data: hashlib.sha256(data).hexdigest()
            enc = lambda data: json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
            frame = root / "sequence-media-library-003-chromium-landscape-touch-linux.png"
            frame.write_bytes(b"sequence fixture")
            binding = {"project": "chromium-landscape-touch", "state": "media-library", "environmentHash": "d" * 64}
            images = [{"name": "sequence-media-library-003.png", "sha256": sha(frame.read_bytes())}]
            src = {"sourceCommit": "a" * 40, "sourceTree": "b" * 40}
            proof = enc({
                **src, "decision": "approved-sequence",
                "imagesSha256": sha(enc(images)), "bindingSha256": sha(enc(binding)),
            })
            manifest = root / "sequence-media-library-chromium-landscape-touch-linux.json"
            pair = manifest.with_suffix(".review.json")
            pair.write_bytes(proof)
            manifest.write_bytes(enc({
                "schemaVersion": 1, "binding": binding, "images": images,
                "review": {**src, "recordSha256": sha(proof)},
            }))
            self.assertEqual(validate_snapshot_inventory(root, stills), (24, 1))
            with self.assertRaisesRegex(ValueError, "inventory_changed"):
                validate_snapshot_inventory(root, stills[:-1])
            extra = root / "sequence-extra.png"
            extra.touch()
            with self.assertRaisesRegex(ValueError, "inventory_unreviewed"):
                validate_snapshot_inventory(root, stills)
            extra.unlink()
            frame.write_bytes(b"tampered")
            with self.assertRaisesRegex(ValueError, "frame_changed"):
                validate_snapshot_inventory(root, stills)
            frame.write_bytes(b"sequence fixture")
            pair.write_bytes(proof + b" ")
            with self.assertRaisesRegex(ValueError, "review_invalid"):
                validate_snapshot_inventory(root, stills)
            pair.unlink()
            with self.assertRaisesRegex(ValueError, "review_missing"):
                validate_snapshot_inventory(root, stills)

    def test_failed_partial_or_drifted_runs_cannot_renew(self):
        for failure in ["process", "partial", "drift", "baseline"]:
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                snapshots = root / SNAPSHOTS
                snapshots.mkdir(parents=True)
                names = [f"media-library-capture-{n:02d}-linux.png" for n in range(24)]
                for name in names:
                    (snapshots / name).touch()
                original = json.dumps({"sourceCommit": "b" * 40, "screenshots": names})
                review = root / REVIEW
                review.parent.mkdir(parents=True)
                review.write_text(original)
                report = {"stats": {"expected": 24, "skipped": 12, "unexpected": 0, "flaky": 0}}
                if failure == "partial":
                    report["stats"]["expected"] = 23
                with (
                    patch("scripts.python.renew_media_visual_review.ROOT", root),
                    patch("scripts.python.renew_media_visual_review.clean_source", side_effect=["a" * 40, "c" * 40]),
                    patch("scripts.python.renew_media_visual_review.git", side_effect=lambda *args: {
                        "rev-parse": "d" * 40, "merge-base": "b" * 40,
                        "diff": "changed.png" if failure == "baseline" else "",
                    }[args[0]]),
                    patch("scripts.python.renew_media_visual_review.subprocess.run", return_value=Mock(returncode=1 if failure == "process" else 0, stdout=json.dumps(report), stderr="")) as run,
                    self.assertRaises(ValueError),
                ):
                    renew()
                self.assertEqual(review.read_text(), original)
                if failure == "baseline":
                    run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
