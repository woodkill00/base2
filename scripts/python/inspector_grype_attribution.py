#!/usr/bin/env python3
"""Project sanitized advisory attribution; never change the normalized gate."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import sys

from security_result_adapter import atomic_json, empty_counts, sarif_counts, validate_result

IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.+~:%@-]{0,191}\Z")
TAG = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.+~:%@-]{0,95}\Z")
DIGEST = re.compile(r"(?:sha256:)?[a-f0-9]{64}\Z")
ROW_LIMIT = 5000
RAW_LIMIT = 32 * 1024 * 1024


class Unattributed(ValueError):
    pass


def expect(ok, category):
    if not ok:
        raise Unattributed(category)


def token(value, allowed=IDENTIFIER):
    expect(isinstance(value, str) and allowed.fullmatch(value), "unsafe-or-missing-identifier")
    return value


def read(path):
    expect(path.stat().st_size <= RAW_LIMIT, "input-size")
    raw = path.read_bytes()
    return json.loads(raw), hashlib.sha256(raw).hexdigest()


def digest(path):
    expect(path.stat().st_size <= RAW_LIMIT, "input-size")
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def report_db(db):
    # The presenter passes version-specific database metadata through as an object.
    # Copy only exact harmless field names and scalar shapes, not original objects.
    out = {}
    key_map = {"built": "built", "builtAt": "built", "checksum": "checksum",
               "schemaVersion": "schemaVersion", "version": "version"}
    iso = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?(?:Z|[+-]\d{2}:\d{2})\Z")
    for item in [db, db.get("status"), db.get("metadata")] if isinstance(db, dict) else []:
        if not isinstance(item, dict):
            continue
        for orig, dest in key_map.items():
            value = item.get(orig)
            if orig in {"built", "builtAt"}:
                good = isinstance(value, str) and iso.fullmatch(value)
            elif orig == "checksum":
                good = isinstance(value, str) and DIGEST.fullmatch(value)
            else:
                good = ((type(value) is int and 0 <= value <= 100000)
                        or (isinstance(value, str) and re.fullmatch(r"\d+(?:\.\d+){0,3}", value)))
            if good:
                expect(dest not in out or out[dest] == value, "database-metadata-conflict")
                out[dest] = value
    return out


def project(sarif, raw, norm, sarif_sha, source_commit):
    validate_result(norm)
    expect(norm["tool"] == "grype-media-inspector" and norm["family"] == "dependency"
           and norm["sourceCommit"] == source_commit and norm["rawArtifactSha256"] == sarif_sha, "normalizer-binding")
    expect(sarif["version"] == "2.1.0" and len(sarif["runs"]) == 1, "sarif-layout")
    run = sarif["runs"][0]
    driver = run["tool"]["driver"]
    desc = raw["descriptor"]
    expect(desc["version"] == driver["version"] == "0.121.0"
           and desc["name"].lower() == driver["name"].lower() == "grype", "scanner-version")
    rules = driver.get("rules") or []
    by_id = {v["id"]: v for v in rules}
    expect(len(by_id) == len(rules), "duplicate-rules")
    results, matches = run["results"], raw["matches"]
    expect(isinstance(results, list) and isinstance(matches, list)
           and len(results) == len(matches) <= ROW_LIMIT, "result-count")
    rows = []
    aggregate = empty_counts()
    for pos, (result, match) in enumerate(zip(results, matches, strict=True)):
        v, a = match["vulnerability"], match["artifact"]
        advisory, pkg, ver = token(v["id"]), token(a["name"]), token(a["version"])
        kind = token(a["type"], TAG)
        rule_id = result["ruleId"]
        expect(rule_id == f"{advisory}-{pkg}" and rule_id in by_id, "result-rule-mismatch")
        # This exact pinned presenter template checks same-rule matches with
        # different versions/types without retaining prose or path information.
        message = result["message"]["text"]
        expect(isinstance(message, str) and
               f" vulnerability in {kind} package: {pkg}, version {ver} was found " in message,
               "result-package-instance-mismatch")
        rule = by_id[rule_id]
        one = {"version": "2.1.0", "runs": [{"tool": {"driver": {"rules": rules}}, "results": [result]}]}
        bucket = sarif_counts(one, "high")
        for key in aggregate:
            aggregate[key] += bucket[key]
        sev = next(k for k, count in bucket.items() if k != "total" and count == 1)
        scores = [float(s) for item in (rule, result)
                  if (s := (item.get("properties") or {}).get("security-severity")) is not None]
        expect(all(math.isfinite(x) for x in scores), "nonfinite-score")
        fix = v.get("fix") or {}
        details = match.get("matchDetails") or []
        fix_vers = fix.get("versions") or []
        expect(len(details) <= 100 and len(fix_vers) <= 100, "row-size")
        rows.append({"resultIndex": pos, "gateSeverity": sev, "gateScore": max(scores, default=None),
                     "advisory": advisory, "package": pkg, "version": ver, "packageType": kind,
                     "namespace": token(v["namespace"]) if v.get("namespace") else None,
                     "matchers": sorted({token(x["matcher"], TAG) for x in details}),
                     "fixState": token(fix["state"], TAG) if fix.get("state") else None,
                     "fixVersions": [token(x) for x in fix_vers]})
    expect(aggregate == norm["counts"] == sarif_counts(sarif, "high"), "gate-count-mismatch")
    alerts = raw.get("alertsByPackage") or []
    expect(len(alerts) <= ROW_LIMIT, "alert-count")
    warnings = []
    for item in alerts:
        p = item["package"]
        warnings.append({"package": token(p["name"]), "version": token(p["version"]),
                         "packageType": token(p["type"], TAG), "alertCount": len(item["alerts"])})
    return {"counts": aggregate, "rows": rows, "packageAlerts": warnings,
            "grypeVersion": desc["version"], "database": report_db(desc.get("db"))}


def main():
    p = argparse.ArgumentParser()
    for name in ("sarif", "json", "normalized", "sbom", "output"):
        p.add_argument("--"+name, type=Path, required=True)
    p.add_argument("--image", required=True)
    p.add_argument("--source", required=True)
    a = p.parse_args()
    result = {"schemaVersion": 1, "status": "unattributed"}
    try:
        expect(re.fullmatch(r"sha256:[a-f0-9]{64}", a.image), "image-identity")
        expect(re.fullmatch(r"[a-f0-9]{40}", a.source), "source-identity")
        result.update(imageId=a.image, sourceCommit=a.source)
        norm, norm_hash = read(a.normalized)
        validate_result(norm)
        result.update(normalizedSha256=norm_hash, counts=norm["counts"])
        sarif, sh = read(a.sarif)
        raw, jh = read(a.json)
        result.update(sarifSha256=sh, grypeJsonSha256=jh, sbomSha256=digest(a.sbom))
        result.update(project(sarif, raw, norm, sh, a.source))
        result["status"] = "attributed"
    except Unattributed as exc:
        result["reason"] = str(exc)
    except (ValueError, KeyError, TypeError, AttributeError, OSError, OverflowError):
        result["reason"] = "invalid-or-unavailable-input"
    atomic_json(a.output, result)
    print("BASE2_INSPECTOR_ATTRIBUTION",result["status"],result.get("reason", "verified"),
          result.get("counts", {}).get("total", 0))
    return 0 if result["status"] == "attributed" else 1


if __name__ == "__main__":
    sys.exit(main())
