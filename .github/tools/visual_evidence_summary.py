"""Summarize an existing Base2 visual evidence ZIP without rerunning or editing tests."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import subprocess
import zipfile

HEX40 = re.compile(r"[0-9a-f]{40}")
HEX64 = re.compile(r"[0-9a-f]{64}")
ITEM = re.compile(r"sequence-[a-z0-9-]{1,160}\.json")
SCOPE = re.compile(
    r"e2e/(?:workspace|media|operations|layout|journeys)/"
    r"[a-z0-9-]{1,70}\.spec\.ts-snapshots/sequence-[a-z0-9-]{1,180}\.json"
)
FIELDS = frozenset(
    "project test route state target routeStateHash environmentHash fixtureVersion "
    "dependencyHash geometryVersion pixelPolicy schedule".split()
)
RECEIPT_LIMIT = 512 * 1024
MAX_MEMBERS = 20_000
MAX_RECEIPTS = 600
MAX_ARCHIVE = 512 * 1024 * 1024


def sha(data):
    return hashlib.sha256(data).hexdigest()


def json_read(raw):
    def pairs(items):
        out = {}
        for key, value in items:
            if key in out:
                raise ValueError("duplicate JSON key")
            out[key] = value
        return out
    return json.loads(raw, object_pairs_hook=pairs)


def binding_valid(binding):
    return (
        isinstance(binding, dict)
        and binding.keys() == FIELDS
        and all(isinstance(binding[k], str) and HEX64.fullmatch(binding[k])
                for k in ("dependencyHash", "environmentHash", "routeStateHash"))
    )


def classify(checkout, record):
    name = record.get("referenceManifest")
    if not isinstance(name, str) or not SCOPE.fullmatch(name):
        return None, "scope-invalid", []
    if record.get("complete") is not True:
        return name, "comparison-incomplete", []
    if record.get("manifestError") is None:
        return name, "no-reference-error", []
    root = (checkout / "react-app").resolve()
    path = root / name
    if path.resolve() != path:
        return name, "scope-invalid", []
    try:
        with path.open("rb") as stream:
            raw = stream.read(RECEIPT_LIMIT + 1)
    except FileNotFoundError:
        return name, "reference-missing", []
    except OSError:
        return name, "reference-unreadable", []
    if len(raw) > RECEIPT_LIMIT:
        return name, "reference-invalid", []
    digest = record.get("referenceManifestSha256")
    if not isinstance(digest, str) or not HEX64.fullmatch(digest) or sha(raw) != digest:
        return name, "reference-digest-mismatch", []
    try:
        manifest = json_read(raw)
    except (ValueError, RecursionError):
        return name, "reference-invalid", []
    actual = record.get("binding")
    expected = manifest.get("binding") if isinstance(manifest, dict) else None
    if not binding_valid(actual) or not binding_valid(expected):
        return name, "binding-invalid", []
    diff = sorted(k for k in FIELDS if actual[k] != expected[k])
    if diff == ["dependencyHash"]:
        return name, "dependency-fingerprint-changed", diff
    if diff == ["environmentHash"]:
        return name, "runner-fingerprint-changed", diff
    if diff:
        return name, "binding-fields-changed", diff
    return name, "reference-refused-unclassified", []


def report(archive, expected_sha, checkout, source, tree, run, attempt):
    if archive.stat().st_size > MAX_ARCHIVE:
        raise ValueError("archive exceeds limit")
    with archive.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != expected_sha:
            raise ValueError("archive checksum mismatch")
    groups = Counter()
    rows = []
    with zipfile.ZipFile(archive) as z:
        members = z.infolist()
        if len(members) > MAX_MEMBERS or len({m.filename for m in members}) != len(members):
            raise ValueError("invalid ZIP member inventory")
        for info in members:
            p = PurePosixPath(info.filename)
            if not ITEM.fullmatch(p.name):
                continue
            if (len(rows) >= MAX_RECEIPTS or p.is_absolute() or ".." in p.parts
                    or info.file_size > RECEIPT_LIMIT):
                raise ValueError("invalid ZIP receipt inventory")
            record = json_read(z.read(info))
            if not isinstance(record, dict) or record.get("kind") != "sequence-comparison":
                continue
            if record.get("schemaVersion") != 1 or tuple(record.get(k) for k in (
                "sourceCommit", "sourceTree", "runId", "attempt"
            )) != (source, tree, run, attempt):
                raise ValueError("receipt identity mismatch")
            scope, reason, fields = classify(checkout, record)
            groups[reason] += 1
            rows.append({"scope": scope, "reason": reason, "differingFields": fields})
    if not rows:
        raise ValueError("no exact sequence receipts found")
    return {
        "schemaVersion": 1,
        "sourceCommit": source, "sourceTree": tree, "runId": run, "attempt": attempt,
        "diagnoses": dict(sorted(groups.items())), "receipts": rows,
        "note": "A metadata diagnosis does not prove matching pixels or approve any reference.",
    }


def tracked_tree(checkout):
    return subprocess.run(
        ["git", "-C", str(checkout), "rev-parse", "HEAD^{tree}"],
        capture_output=True, check=True, text=True, timeout=5,
    ).stdout.strip()


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--archive", type=Path, required=True)
    ap.add_argument("--sha256", required=True)
    ap.add_argument("--checkout", type=Path, required=True)
    ap.add_argument("--source", required=True)
    ap.add_argument("--tree", required=True)
    ap.add_argument("--run", required=True)
    ap.add_argument("--attempt", required=True)
    a = ap.parse_args()
    if (not HEX64.fullmatch(a.sha256) or not HEX40.fullmatch(a.source)
            or not HEX40.fullmatch(a.tree) or not re.fullmatch(r"[1-9][0-9]{0,19}", a.run)
            or not re.fullmatch(r"[1-9][0-9]{0,5}", a.attempt)):
        ap.error("invalid identity or checksum")
    try:
        if tracked_tree(a.checkout) != a.tree:
            raise ValueError("checkout tree differs")
        result = report(a.archive, a.sha256, a.checkout, a.source, a.tree, a.run, a.attempt)
    except (OSError, ValueError, RecursionError, zipfile.BadZipFile, NotImplementedError, subprocess.SubprocessError):
        ap.exit(2, "Could not verify the visual evidence or its exact attempt.\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
