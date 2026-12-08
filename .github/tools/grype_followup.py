#!/usr/bin/env python3
"""Replay unfiltered Grype on the exact archived inspector SBOM."""
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys


GRYPE_VERSION = "0.121.0"
GRYPE_LINUX_AMD64 = "bd511334178bc3002eb9eb58880f89e01e35f7fed7cfbe671171127a8afa3596"
SEVERITIES = {"critical", "high", "medium", "low", "negligible", "unknown"}
BLOCKING = {"critical", "high", "unknown"}
FIELDS = ("advisory", "namespace", "package", "version", "packageType", "purl")


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def load(path):
    if path.stat().st_size > 128 * 1024 * 1024:
        raise ValueError("JSON input exceeds 128 MiB")
    return json.loads(path.read_text(encoding="utf-8"))


def save(path, value):
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def inventory(report):
    desc = report["descriptor"]
    if (desc["name"] != "grype" or desc["version"] != GRYPE_VERSION
            or desc["db"]["status"]["valid"] is not True
            or not isinstance(desc["db"]["status"]["built"], str)
            or not desc["db"]["status"]["built"]):
        raise ValueError("invalid scanner version or database receipt")
    if report.get("ignoredMatches") not in ([], None):
        raise ValueError("filtered/grype ignored results are not accepted")
    if not isinstance(report["matches"], list):
        raise ValueError("invalid scanner matches")
    results = {}
    for row in report["matches"]:
        vuln, pkg = row["vulnerability"], row["artifact"]
        key = (vuln["id"], vuln["namespace"], pkg["name"], pkg["version"],
               pkg["type"], pkg["purl"])
        if not all(isinstance(v, str) for v in key) or not all(key[:4]):
            raise ValueError("invalid finding identity")
        severity = vuln["severity"].lower()
        if severity not in SEVERITIES:
            severity = "unknown"
        results.setdefault(key, Counter())[severity] += 1
    return results


def difference(before, after):
    groups = {"still_reported": [], "changed": [], "newly_reported": [], "no_longer_reported": []}
    for key in sorted(before.keys() | after.keys()):
        a, b = before.get(key), after.get(key)
        label = ("newly_reported" if a is None else "no_longer_reported" if b is None
                 else "still_reported" if a == b else "changed")
        groups[label].append(dict(zip(FIELDS, key), before=dict(a or {}), after=dict(b or {})))
    return groups


def run(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    for arg in ("grype", "db-archive", "sbom", "baseline", "attribution", "output"):
        p.add_argument("--" + arg, type=Path, required=True)
    p.add_argument("--db-sha256", required=True, help="official Anchore manifest archive digest")
    a = p.parse_args(argv)
    out = a.output.resolve()
    try:
        out.mkdir(mode=0o700)
    except OSError as exc:
        p.error(f"output must be new: {exc}")
    receipt = {"status": "error", "scannerVersion": GRYPE_VERSION}
    try:
        pinned = sha(a.grype)
        if pinned != GRYPE_LINUX_AMD64:
            raise ValueError("Grype binary does not match the hosted Linux amd64 pin")
        sbom_hash, baseline_hash, db_digest = sha(a.sbom), sha(a.baseline), sha(a.db_archive)
        if db_digest != a.db_sha256.removeprefix("sha256:").lower():
            raise ValueError("database archive digest differs from the official manifest")
        proof = load(a.attribution)
        if (proof["status"] != "attributed" or proof["grypeVersion"] != GRYPE_VERSION
                or proof["sbomSha256"] != sbom_hash or proof["grypeJsonSha256"] != baseline_hash):
            raise ValueError("baseline is not bound to this exact SBOM and raw report")
        old_report = load(a.baseline)
        before = inventory(old_report)
        receipt.update(sbomSha256=sbom_hash, baselineReportSha256=baseline_hash,
                       databaseArchiveSha256=db_digest, scannerSha256=pinned,
                       sourceCommit=proof["sourceCommit"], imageId=proof["imageId"])
        root = out / "runtime"
        root.mkdir(mode=0o700)
        config = root / "strict.yaml"
        config.write_text("ignore: []\nvex-documents: []\n", encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if not k.startswith("GRYPE_")}
        env.update(GRYPE_DB_CACHE_DIR=str(root / "db"), GRYPE_DB_AUTO_UPDATE="false",
                   GRYPE_CHECK_FOR_APP_UPDATE="false")
        # No inherited scanner config, global ignore rules or VEX exceptions.
        cmd = [str(a.grype.resolve()), "--config", str(config)]
        with (out / "db-import.log").open("wb") as log:
            imp = subprocess.run(cmd + ["db", "import", str(a.db_archive.resolve())],
                                 cwd=root, env=env, stdout=log, stderr=log, timeout=240)
        receipt["importExit"] = imp.returncode
        if imp.returncode != 0:
            raise ValueError("database import failed; see db-import.log")
        with (out / "raw-scan.json").open("wb") as raw, (out / "scan.stderr").open("wb") as log:
            proc = subprocess.run(cmd + ["sbom:" + str(a.sbom.resolve()), "--fail-on", "high",
                                         "-o", "json"], cwd=root, env=env, stdout=raw,
                                  stderr=log, timeout=240)
        receipt["scanExit"] = proc.returncode
        if proc.returncode not in (0, 2):
            raise ValueError("Grype failed without delivering an accepted verdict")
        if sha(a.sbom) != sbom_hash:
            raise ValueError("SBOM changed during the scan")
        new_report = load(out / "raw-scan.json")
        after = inventory(new_report)
        counts = Counter()
        for severities in after.values():
            counts.update(severities)
        if (proc.returncode == 2) != bool(counts["high"] + counts["critical"]):
            raise ValueError("scanner exit does not match reported severity")
        changes = difference(before, after)
        receipt.update(status="completed", strictGate="blocked" if BLOCKING.intersection(counts) else "clear",
                       counts=dict(counts), rawScanSha256=sha(out / "raw-scan.json"),
                       baselineDatabaseBuiltAt=old_report["descriptor"]["db"]["status"]["built"],
                       replayDatabaseBuiltAt=new_report["descriptor"]["db"]["status"]["built"],
                       differenceCounts={k: len(v) for k, v in changes.items()})
        save(out / "findings.json", changes)
        save(out / "receipt.json", receipt)
        print(f"Unfiltered strict gate: {receipt['strictGate']}. See {out / 'findings.json'}.")
        return 2 if receipt["strictGate"] == "blocked" else 0
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError) as exc:
        receipt["error"] = str(exc)
        save(out / "receipt.json", receipt)
        print(f"Replay incomplete: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(run())
