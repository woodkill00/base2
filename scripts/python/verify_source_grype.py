"""Validate Grype report and live database provenance before exporting evidence."""
import datetime as dt
import json
from pathlib import Path
import re
import sys
from urllib.parse import parse_qs, urlsplit

MAX_REPORT = 32 * 1024 * 1024
MAX_AGE_SECONDS = 120 * 3600
HEX_SHA = re.compile(r"sha256:[0-9a-f]{64}")


def _load(path, maximum):
    with path.open("rb") as source:
        raw = source.read(maximum + 1)
    if not 0 < len(raw) <= maximum:
        raise ValueError("size")
    result = json.loads(raw)
    if type(result) is not dict:
        raise ValueError("json_shape")
    return result


def verify(report, db_root, status_path, raw_exit, now):
    if raw_exit not in (0, 2):
        raise ValueError("scan_exit")
    sarif = _load(report, MAX_REPORT)
    if sarif.get("version") != "2.1.0" or type(sarif.get("runs")) is not list or len(sarif["runs"]) != 1:
        raise ValueError("sarif_runs")
    run = sarif["runs"][0]
    if type(run) is not dict or type(run.get("tool")) is not dict:
        raise ValueError("sarif_tool")
    driver = run["tool"].get("driver")
    if type(driver) is not dict or (driver.get("name"), driver.get("version")) != ("grype", "0.110.0"):
        raise ValueError("sarif_driver")
    results = run.get("results")
    if (type(results) is not list or any(type(r) is not dict for r in results)
            or (raw_exit == 2 and not results)):
        raise ValueError("sarif_results")
    db = _load(status_path, 4096)
    if (db.get("valid") is not True or type(db.get("schemaVersion")) is not str
            or not re.fullmatch(r"v6\.\d+\.\d+", db["schemaVersion"])
            or type(db.get("path")) is not str
            or Path(db["path"]).resolve() != (db_root / "6/vulnerability.db").resolve()):
        raise ValueError("db_status")
    built_text = db.get("built")
    if type(built_text) is not str or not built_text.endswith("Z"):
        raise ValueError("db_built")
    built = dt.datetime.fromisoformat(built_text)
    age = (now - built).total_seconds()
    if not 0 <= age <= MAX_AGE_SECONDS:
        raise ValueError("db_age")
    origin = _load(db_root / "6/import.json", 4096)
    if type(origin.get("source")) is not str or type(origin.get("digest")) is not str:
        raise ValueError("db_origin")
    url = urlsplit(origin["source"])
    query = parse_qs(url.query, strict_parsing=True, max_num_fields=1)
    checksums = query.get("checksum", [])
    if (url.scheme != "https" or url.netloc != "grype.anchore.io" or url.fragment
            or not re.fullmatch(r"/databases/v6/vulnerability-db_v6\.[0-9A-Za-z_.:+-]+\.tar\.zst", url.path)
            or len(checksums) != 1 or not HEX_SHA.fullmatch(checksums[0])
            or not re.fullmatch(r"xxh64:[0-9a-f]{16}", origin["digest"])):
        raise ValueError("db_checksum")
    return {"rawExit": raw_exit, "databaseVersion": db["schemaVersion"], "databaseBuiltAt": built_text,
            "databaseArchiveSha256": checksums[0], "databaseInstalledDigest": origin["digest"],
            "databaseAgeSeconds": int(age), "sarifResultCount": len(results)}


def main():
    report, cache, status, raw_exit, receipt = sys.argv[1:]
    try:
        outcome = verify(Path(report), Path(cache), Path(status), int(raw_exit), dt.datetime.now(dt.UTC))
    except (ValueError, TypeError, OSError, OverflowError, RecursionError):
        print("source-grype-evidence-invalid", file=sys.stderr)
        return 1
    Path(receipt).write_text(json.dumps(outcome, sort_keys=True) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
