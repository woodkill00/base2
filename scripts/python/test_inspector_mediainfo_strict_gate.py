"""Gate regression tests: exact evidence, scan errors, and no exception path."""
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import inspector_mediainfo_strict_gate as gate


class MediaInfoStrictGate(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = "a" * 40
        self.image = "sha256:" + "b" * 64
        (self.root / "media-inspector-image-id.txt").write_text(self.image + "\n")
        (self.root / "api").mkdir()
        self.stages = dict.fromkeys(gate.STAGES, "success")
        self.apk = {"name": "libmediainfo", "version": "26.10-r1",
                    "purl": "pkg:apk/alpine/libmediainfo@26.10-r1"}
        self.raw_sbom = {"components": [self.apk]}
        self.sbom = {"components": [self.apk, {"purl": "pkg:generic/mediainfo@26.10",
                     "cpe": "cpe:2.3:a:mediaarea:mediainfo:26.10:*:*:*:*:*:*:*"}]}
        self.coverage = {"schemaVersion": 1, "profile": "mediainfo", "alpineRelease": "3.25.1",
                         "apkCount": 1, "ffmpegArtifactsAbsent": True,
                         "library": {"path": "/usr/lib/libmediainfo.so.0", "sha256": gate.LIB_SHA,
                                     "package": "libmediainfo", "version": "26.10-r1", "apkSha256": gate.APK_SHA}}
        self.lock = {"apks": [{"name": "libmediainfo", "version": "26.10-r1", "sha256": gate.APK_SHA}]}
        self.raw = {"ignoredMatches": [], "matches": []}
        self.projection = {"rows": [], "counts": {"total": 0}}
        self.write("api/media-inspector-alpine-mediainfo.lock.json", self.lock)
        self.write("media-inspector-mediainfo-coverage.json", self.coverage)
        self.write("media-inspector-sbom.raw.cdx.json", self.raw_sbom)
        self.uploads = {"schemaVersion": 1, "imageId": self.image, "sourceCommit": self.source,
                        "status": "pass", "signedSpoolE2E": True, "audioDurationVerified": True,
                        "profile": "mediainfo", "audioAdmissionCases": list(gate.AUDIO_CASES),
                        "videoAdmissionCases": {"webm-vp9-synthetic": {"durationSeconds": 0.6, "streams": 1},
                                                "webm-saved-vp9": {"durationSeconds": 0.6, "streams": 1},
                                                "webm-saved-vp8-opus": {"durationSeconds": 2.508, "streams": 2, "pixels": 230400,
                                                                       "previewWidth": 640, "previewHeight": 360}},
                        "observedMediaTypes": ["image/png", "application/pdf", "audio/mpeg", "audio/ogg", "video/mp4", "video/webm"]}
        self.write("media-inspector-mediainfo-uploads.json", self.uploads)
        self.bind()

    def write(self, path, body):
        data = json.dumps(body, sort_keys=True).encode()
        (self.root / path).write_bytes(data)
        return sha256(data).hexdigest()

    def bind(self):
        self.attribution = {"status": "attributed", "sourceCommit": self.source, "imageId": self.image,
            "grypeJsonSha256": self.write("media-inspector-grype.json", self.raw),
            "sarifSha256": self.write("media-inspector-grype.sarif.json", {"runs": []}),
            "normalizedSha256": self.write("media-inspector-grype.normalized.json", {"test": True}),
            "sbomSha256": self.write("media-inspector-sbom.cdx.json", self.sbom), **self.projection}
        self.write("media-inspector-grype.attribution.json", self.attribution)

    def result(self, scan=0, norm=0):
        with patch.object(gate, "project", return_value=self.projection):
            return gate.verify(self.root, self.source, self.image, scan, norm, self.stages)

    def rejects(self, reason, scan=0, norm=0):
        with self.assertRaisesRegex(gate.Rejected, reason):
            self.result(scan, norm)

    def test_complete_clean_evidence_passes(self):
        self.assertEqual((self.result()["status"], self.result()["excepted"]), ("passed", []))

    def test_missing_or_skipped_exercise_is_not_green(self):
        for stage in gate.STAGES:
            with self.subTest(stage=stage):
                self.stages[stage] = "skipped"
                self.rejects("required-media-evidence-stage-not-success")
                self.stages[stage] = "success"

    def test_upload_receipt_must_bind_exact_image_and_verify_audio(self):
        for key, value in (("imageId", "sha256:" + "0" * 64), ("audioDurationVerified", False),
                           ("profile", "ffprobe"), ("audioAdmissionCases", []), ("observedMediaTypes", ["audio/ogg"])):
            with self.subTest(key=key):
                self.write("media-inspector-mediainfo-uploads.json", {**self.uploads, key: value})
                self.rejects("invalid-exact-image-upload-receipt")

    def test_webm_must_be_observed_and_duration_and_stream_count_signed(self):
        for update in (
            {"observedMediaTypes": [s for s in self.uploads["observedMediaTypes"] if s != "video/webm"]},
            {"videoAdmissionCases": {}},
            {"videoAdmissionCases": {"webm-vp9-synthetic": {"durationSeconds": 0.5, "streams": 1}}},
            {"videoAdmissionCases": {"webm-vp9-synthetic": {"durationSeconds": 0.6, "streams": True}}},
        ):
            with self.subTest(update=update):
                self.write("media-inspector-mediainfo-uploads.json", {**self.uploads, **update})
                self.rejects("invalid-exact-image-upload-receipt")

    def test_saved_pair_required_independently_of_legacy_cases(self):
        expected = self.uploads["videoAdmissionCases"]
        missing = {k: v for k, v in expected.items() if k != "webm-saved-vp8-opus"}
        self.write("media-inspector-mediainfo-uploads.json", {**self.uploads, "videoAdmissionCases": missing})
        self.rejects("invalid-exact-image-upload-receipt")
        for key, value in (("durationSeconds", 2.500), ("streams", 1), ("pixels", 76800),
                           ("pixels", 230400.0), ("previewWidth", 320), ("previewHeight", 360.0)):
            with self.subTest(key=key):
                pair = {**expected["webm-saved-vp8-opus"], key: value}
                self.write("media-inspector-mediainfo-uploads.json", {**self.uploads, "videoAdmissionCases":
                           {**expected, "webm-saved-vp8-opus": pair}})
                self.rejects("invalid-exact-image-upload-receipt")

    def test_wrong_image_fails(self):
        self.attribution["imageId"] = "sha256:" + "f" * 64
        self.write("media-inspector-grype.attribution.json", self.attribution)
        self.rejects("unbound-scanner-inputs")

    def test_swapped_sbom_fails(self):
        self.write("media-inspector-sbom.cdx.json", {"components": []})
        self.rejects("unbound-scanner-inputs")

    def test_rewritten_attribution_fails(self):
        self.attribution["counts"] = {"total": 99}
        self.write("media-inspector-grype.attribution.json", self.attribution)
        self.rejects("unbound-attribution-projection")

    def test_hidden_or_unattributed_mediainfo_fails(self):
        self.sbom["components"].pop()
        self.bind()
        self.rejects("enriched-sbom-mediainfo-cpe-missing")

    def test_ffmpeg_fallback_fails(self):
        self.sbom["components"].append({"name": "libavformat"})
        self.bind()
        self.rejects("ffmpeg-artifact-in-enriched-sbom")

    def test_ignored_match_fails(self):
        self.raw["ignoredMatches"].append({"test": True})
        self.bind()
        self.rejects("scan-ignores-present")

    def test_high_critical_and_unknown_block_without_exceptions(self):
        for level in ("critical", "high", "unknown"):
            with self.subTest(level=level):
                self.projection = {"rows": [{"advisory": "CVE-2021-30473", "package": "libaom",
                    "version": "3.14.1", "namespace": "nvd:cpe", "gateSeverity": level}],
                    "counts": {"total": 1, level: 1}}
                self.bind()
                result = self.result(0 if level == "unknown" else 2, 1)
                self.assertEqual((result["status"], result["excepted"], len(result["blocking"])),
                                 ("failed", [], 1))

    def test_scanner_infrastructure_error_is_not_a_clean_scan(self):
        self.rejects("unexpected-scan-exit", 1, 0)


if __name__ == "__main__":
    unittest.main()
