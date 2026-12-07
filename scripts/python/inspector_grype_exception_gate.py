"""Evaluate the inspector-only security threshold, retaining raw results.

The exact linked AOM release includes fixes 4efe20e99dcd, 6e31957b6dc6
and 12adc723acf0. The libssh project marks CVE-2026-59850 fixed in
0.12.1. Scope is restricted to the verified static archives, observed
NVD CPE records and a fixed UTC cut-off. No release-wide exemption.
"""
from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
import json
import sys
import re

EXPIRY = datetime(2026, 12, 22, tzinfo=timezone.utc)
BLOCKING = {"critical", "high", "unknown"}
NAMES = {
    "libaom": ("3.14.1", "9565900aa917174f89a0f36f9d0e6cce9eabeaef8b4961e917d451b252c75b4d"),
    "libssh": ("0.12.1", "27752ed5cfa8845669f409eaae77c0389e10fc440db8d5cc482fc7ff9db2d6f8"),
}
RULES = {
    "CVE-2021-30473": ("libaom", "critical", "fixed", ["2021-04-07"]),
    "CVE-2021-30474": ("libaom", "critical", "fixed", ["2021-03-30"]),
    "CVE-2021-30475": ("libaom", "critical", "fixed", ["2021-03-24"]),
    "CVE-2026-59850": ("libssh", "high", None, []),
}
SIGNALS = {"critical", "high", "moderate", "low", "unknown"}


def classify(report, provenance, scanner, scan_exit, normalization_exit, now):
    if (report["status"] != "attributed" or report["grypeVersion"] != "0.121.0"
        or provenance["coverageComplete"] is not True or provenance["unresolved"]
        or scanner.get("ignoredMatches") or scan_exit not in (0, 2)
        or normalization_exit not in (0, 1)):
        raise ValueError("invalid scanner or provenance receipt")
    rows = report["rows"]
    if len(rows) != len(scanner["matches"]):
        raise ValueError("unbound scanner rows")
    counts = Counter(r["gateSeverity"] for r in rows)
    if set(counts) - SIGNALS or report["counts"] != {**{k: counts[k] for k in SIGNALS}, "total": len(rows)}:
        raise ValueError("inconsistent severity counts")
    if (scan_exit == 2) != bool(counts["high"] + counts["critical"]) or (
        normalization_exit == 1
    ) != bool(counts["critical"] + counts["high"] + counts["unknown"]):
        raise ValueError("unexpected scanner or normalization exit")
    excepted, blocking = [], []
    repeated = Counter(r["advisory"] for r in rows if r["gateSeverity"] in BLOCKING)
    for i, r in enumerate(rows):
        if r["resultIndex"] != i:
            raise ValueError("unexpected result index")
        if r["gateSeverity"] not in BLOCKING:
            continue
        advisory, pkg, raw = r["advisory"], r["package"], scanner["matches"][i]
        rule = RULES.get(advisory)
        row_key = {k: r[k] for k in ("advisory", "package", "version", "namespace", "gateSeverity")}
        if (not rule or now >= EXPIRY or repeated[advisory] != 1
            or (pkg, r["gateSeverity"], r["fixState"], r["fixVersions"]) != rule
            or r["namespace"] != "nvd:cpe" or r["matchers"] != ["stock-matcher"]
            or r["packageType"] != "UnknownPackage"):
            blocking.append(row_key)
            continue
        ver, archive_hash = NAMES[pkg]
        purl = f"pkg:generic/{pkg}@{ver}"
        archive = f"{pkg}.a"
        actual = [a for a in provenance["linked"] if a["name"] == pkg or a["archive"] == archive]
        expected = {(b, archive, ver, purl, archive_hash) for b in ("ffmpeg", "ffprobe")}
        identifying = {(a["binary"], a["archive"], a["version"], a["purl"], a["archiveSha256"]) for a in actual}
        locations = raw["artifact"]["locations"]
        if (len(actual) != 2 or identifying != expected or r["version"] != ver
            or raw["artifact"]["purl"] != purl
            or len(locations) != 1 or locations[0]["path"] != "/usr/local/share/base2/alpine-native.bom.json"):
            blocking.append(row_key)
            continue
        excepted.append(row_key)
    return {"expiresAt": EXPIRY.isoformat(), "excepted": excepted, "blocking": blocking,
            "rawBlockingCount": sum(counts[k] for k in BLOCKING), "status": "failed" if blocking else "passed"}


def load(path):
    b = Path(path).read_bytes()
    return json.loads(b), sha256(b).hexdigest()


def run(directory, scan_exit, normalization_exit, source=None, image=None):
    root = Path(directory)
    report, _ = load(root / "media-inspector-grype.attribution.json")
    if source is not None:
        if not re.fullmatch(r"[a-f0-9]{40}", source) or report["sourceCommit"] != source:
            raise ValueError("unexpected checkout identity")
        if not re.fullmatch(r"sha256:[a-f0-9]{64}", image) or report["imageId"] != image:
            raise ValueError("unexpected production image identity")
    scanner, grype_hash = load(root / "media-inspector-grype.json")
    for name, key in (("media-inspector-sbom.cdx.json", "sbomSha256"),
                      ("media-inspector-grype.sarif.json", "sarifSha256"),
                      ("media-inspector-grype.normalized.json", "normalizedSha256")):
        if sha256((root / name).read_bytes()).hexdigest() != report[key]:
            raise ValueError("unbound input digest")
    if grype_hash != report["grypeJsonSha256"]:
        raise ValueError("unbound raw scanner digest")
    p, proof_hash = load(root / "media-inspector-ffmpeg-linked-origins.json")
    parity, _ = load(root / "media-inspector-ffmpeg-codec-parity.json")
    if proof_hash != parity["linkedOriginsSha256"]:
        raise ValueError("unbound archive origin digest")
    result = classify(report, p, scanner, scan_exit, normalization_exit, datetime.now(timezone.utc))
    result.update({
        "sourceCommit": report["sourceCommit"], "imageId": report["imageId"],
        "rawScanExit": scan_exit, "rawNormalizationExit": normalization_exit,
        "grypeJsonSha256": grype_hash, "linkedOriginsSha256": proof_hash,
    })
    return result, report, scanner, p


if __name__ == "__main__":
    try:
        _, directory, scan_exit, norm_exit, source, image = sys.argv
        verdict, *_ = run(directory, int(scan_exit), int(norm_exit), source, image)
    except (AttributeError, KeyError, OSError, TypeError, ValueError):
        print(json.dumps({"status": "failed", "reason": "invalid-or-missing-bound-evidence"}))
        sys.exit(1)
    print(json.dumps(verdict, indent=2))
    sys.exit(1 if verdict["blocking"] else 0)
