"""Fail-closed verdict for the exact MediaInfo production image, with no exceptions."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

from inspector_grype_attribution import project

BLOCKING = {"critical", "high", "unknown"}
APK_SHA = "20072729ddf0cb59c603c90db76ccc6ba8bbc9b9449e10322b08c5b5d7c54750"
LIB_SHA = "51790f10e1d42ee58e291b6ad45469635bac5b4d9f3ca669c9e9b2c1edd4b159"
AUDIO_CASES = ("mp3-cbr-bounded", "mp3-vbr-bounded", "ogg-flac-single", "ogg-opus-large", "ogg-opus-single", "ogg-vorbis-chain", "ogg-vorbis-single")
STAGES = ("coverage", "qpdf", "runtime", "supervisor", "two_uid", "exact_image_uploads")


class Rejected(ValueError):
    pass


def require(condition, reason):
    if not condition:
        raise Rejected(reason)


def load(root, name):
    file = root / name
    require(0 < file.stat().st_size <= 32 * 1024 * 1024, "invalid-evidence-size")
    data = file.read_bytes()
    return json.loads(data), sha256(data).hexdigest()


def valid_media_coverage(coverage, lock, raw_sbom, sbom):
    library = coverage.get("library", {})
    require(coverage.get("schemaVersion") == 1
            and coverage.get("profile") == "mediainfo"
            and coverage.get("alpineRelease") == "3.25.1"
            and (coverage.get("apkCount"), coverage.get("ffmpegArtifactsAbsent")) == (len(lock["apks"]), True)
            and library.get("path") == "/usr/lib/libmediainfo.so.0"
            and library.get("package") == "libmediainfo"
            and library.get("version") == "26.10-r1"
            and library.get("apkSha256") == APK_SHA
            and library.get("sha256") == LIB_SHA, "invalid-mediainfo-native-coverage")
    require(any(r["name"] == "libmediainfo" and r["version"] == "26.10-r1"
                and APK_SHA in r.values() for r in lock["apks"]), "mediainfo-lock-mismatch")
    def is_locked_apk(c):
        return c.get("name") == "libmediainfo" and c.get("version") == "26.10-r1" and (
            c.get("purl") or "").startswith("pkg:apk/alpine/")
    require(any(is_locked_apk(c) for c in raw_sbom["components"]), "raw-sbom-mediainfo-apk-missing")
    require(any(is_locked_apk(c) for c in sbom["components"]), "enriched-sbom-mediainfo-apk-missing")
    require(any(c.get("purl") == "pkg:generic/mediainfo@26.10"
                and any(x.startswith("cpe:2.3:a:mediaarea:mediainfo:26.10:") for x in
                        ([c.get("cpe")] if isinstance(c.get("cpe"), str) else c.get("cpes", [])))
                for c in sbom["components"]), "enriched-sbom-mediainfo-cpe-missing")
    require(not any(re.match(r"^(?:ffmpeg|ffprobe|libav(?:codec|device|filter|format|util|resample)|"
                             r"libsw(?:resample|scale)|libpostproc)(?:$|[-_.0-9])", c.get("name", "").lower())
                    for c in sbom["components"]), "ffmpeg-artifact-in-enriched-sbom")


def verify(root, source, image, scan_exit, norm_exit, stages):
    require(re.fullmatch("[a-f0-9]{40}", source)
            and re.fullmatch("sha256:[a-f0-9]{64}", image), "invalid-run-identity")
    require((root / "media-inspector-image-id.txt").read_text().strip() == image, "image-receipt-mismatch")
    require(set(stages) == set(STAGES) and all(stages[s] == "success" for s in STAGES),
            "required-media-evidence-stage-not-success")
    uploads, uploads_hash = load(root, "media-inspector-mediainfo-uploads.json")
    require(uploads.get("schemaVersion") == 1 and uploads.get("imageId") == image
            and uploads.get("sourceCommit") == source and uploads.get("status") == "pass"
            and uploads.get("signedSpoolE2E") is True and uploads.get("audioDurationVerified") is True
            and uploads.get("profile") == "mediainfo"
            and uploads.get("audioAdmissionCases") == list(AUDIO_CASES)
            and isinstance(uploads.get("observedMediaTypes"), list)
            and uploads.get("videoAdmissionCases") == {
                 "webm-vp9-synthetic": {"durationSeconds": 0.6, "streams": 1},
                 "webm-saved-vp9": {"durationSeconds": 0.6, "streams": 1},
                 "webm-saved-vp8-opus": {"durationSeconds": 2.508, "streams": 2, "pixels": 230400,
                                        "previewWidth": 640, "previewHeight": 360},
            }
            and all(type(case["streams"]) is int for case in uploads["videoAdmissionCases"].values())
            and all(type(uploads["videoAdmissionCases"]["webm-saved-vp8-opus"][field]) is int
                    for field in ("pixels", "previewWidth", "previewHeight"))
            and {"image/png", "application/pdf", "audio/mpeg", "audio/ogg", "video/mp4", "video/webm"} <=
            set(uploads["observedMediaTypes"]), "invalid-exact-image-upload-receipt")
    report, _ = load(root, "media-inspector-grype.attribution.json")
    raw, raw_hash = load(root, "media-inspector-grype.json")
    sarif, sarif_hash = load(root, "media-inspector-grype.sarif.json")
    norm, norm_hash = load(root, "media-inspector-grype.normalized.json")
    sbom, sbom_hash = load(root, "media-inspector-sbom.cdx.json")
    raw_sbom, _ = load(root, "media-inspector-sbom.raw.cdx.json")
    coverage, coverage_hash = load(root, "media-inspector-mediainfo-coverage.json")
    lock, _ = load(root, "api/media-inspector-alpine-mediainfo.lock.json")
    require((report["status"], report["sourceCommit"], report["imageId"], report["grypeJsonSha256"],
             report["sarifSha256"], report["normalizedSha256"], report["sbomSha256"]) ==
            ("attributed", source, image, raw_hash, sarif_hash, norm_hash, sbom_hash),
            "unbound-scanner-inputs")
    valid_media_coverage(coverage, lock, raw_sbom, sbom)
    projection = project(sarif, raw, norm, sarif_hash, source)
    require(all(report[k] == v for k, v in projection.items()), "unbound-attribution-projection")
    require(raw.get("ignoredMatches") in (None, []), "scan-ignores-present")
    counts = Counter(r["gateSeverity"] for r in projection["rows"])
    require(scan_exit in (0, 2) and norm_exit in (0, 1)
            and (scan_exit == 2) == bool(counts["critical"] + counts["high"])
            and (norm_exit == 1) == bool(sum(counts[s] for s in BLOCKING)), "unexpected-scan-exit")
    blocking = [{k: r[k] for k in ("advisory", "package", "version", "namespace", "gateSeverity")}
                for r in projection["rows"] if r["gateSeverity"] in BLOCKING]
    return {"status": "failed" if blocking else "passed", "sourceCommit": source, "imageId": image,
            "scanExit": scan_exit, "normalizationExit": norm_exit, "grypeJsonSha256": raw_hash,
            "sbomSha256": sbom_hash, "coverageSha256": coverage_hash, "uploadReceiptSha256": uploads_hash, "counts": projection["counts"],
            "excepted": [], "blocking": blocking, "stages": stages}


def main():
    try:
        _, directory, scan_exit, norm_exit, source, image, *outcomes = sys.argv
        require(len(outcomes) == len(STAGES), "required-stage-count")
        result = verify(Path(directory), source, image, int(scan_exit), int(norm_exit),
                        dict(zip(STAGES, outcomes, strict=True)))
    except Rejected as exc:
        result = {"status": "failed", "reason": str(exc)}
    except (KeyError, AttributeError, TypeError, ValueError, OSError, OverflowError):
        result = {"status": "failed", "reason": "invalid-or-missing-bound-media-evidence"}
    print(json.dumps(result, sort_keys=True))
    return int(result["status"] != "passed")


if __name__ == "__main__":
    sys.exit(main())
