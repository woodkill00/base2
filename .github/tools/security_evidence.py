"""Supplement security job outcomes with bounded finding identities only."""
import json
import os
from pathlib import Path
import re
import stat
import sys

from run_evidence import write

LIMIT = 8 * 1024 * 1024
ROWS = 40
INPUTS = {
    "pip-audit": ("api-pip-audit.json", "django-pip-audit.json"),
    "sbom-scan": ("grype-source.evidence.json", "grype-inspector.evidence.json"),
}
PACKAGE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9+_.-]{0,62}")
VERSION = re.compile(r"[0-9][0-9A-Za-z~:._+-]{0,47}")
ADVISORY = re.compile(r"(?:CVE|PYSEC)-[0-9]{4}-[0-9]{1,10}|GHSA-[23456789cfghjmpqrvwx]{4}(?:-[23456789cfghjmpqrvwx]{4}){2}")
PRIVATE = re.compile(r"(?i)token|password|secret|credential|gh[pousr]_|github_pat|akia|as[i]a[0-9a-z]{16}|[a-z0-9]{24}")


def findings(data, job, source):
    if job == "sbom-scan":
        if (not re.fullmatch("[a-f0-9]{40}", source) or data["sourceCommit"] != source
                or data["status"] not in ("partial", "attributed")
                or not isinstance(data["rows"], list)):
            raise ValueError
        for row in data["rows"]:
            severity = row["gateSeverity"]
            if severity in ("high", "critical", "unknown"):
                yield row.get("package"), row.get("installedVersion"), row.get("advisory"), severity
        return
    if not isinstance(data["dependencies"], list):
        raise ValueError
    for dep in data["dependencies"]:
        if not isinstance(dep.get("vulns"), list):
            yield None, None, None, None
            continue
        for vuln in dep["vulns"]:
            yield dep.get("name"), dep.get("version"), vuln.get("id"), "unknown"


def summarize(path, job, source):
    result = dict(report=path.name, missing=True, truncated=False, findings=[])
    try:
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
            if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                return result
            raw = f.read(LIMIT + 1)
        if len(raw) > LIMIT:
            result["truncated"] = True
            return result
        data = json.loads(raw)
        incomplete = job == "sbom-scan" and data.get("status") == "partial"
        for name, version, advisory, severity in findings(data, job, source):
            if len(result["findings"]) >= ROWS:
                result["truncated"] = True
                break
            if not all(isinstance(v, str) and pattern.fullmatch(v) and not PRIVATE.search(v)
                       for v, pattern in ((name, PACKAGE), (version, VERSION), (advisory, ADVISORY))):
                incomplete = True
                continue
            result["findings"].append(dict(package=name, version=version,
                                           advisory=advisory, severity=severity))
        result["missing"] = incomplete
    except json.JSONDecodeError:
        result["truncated"] = True
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        pass
    return result


def main(job, folder):
    reports = [summarize(Path(name), job, os.getenv("GITHUB_SHA", "")) for name in INPUTS[job]]
    write(folder, "scanner.json", dict(version=1, job=job, reports=reports,
          missing=any(r["missing"] for r in reports), truncated=any(r["truncated"] for r in reports)))


if __name__ == "__main__":
    main(sys.argv[1], Path(sys.argv[2]))
