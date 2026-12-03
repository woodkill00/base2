"""Retain safe package-level identities from the existing Grype SARIF only."""
import argparse
import hashlib
import json
from pathlib import Path
import re

from security_result_adapter import atomic_json, empty_counts, sarif_counts, validate_result

TOKEN = r"[A-Za-z0-9][A-Za-z0-9_.+~:%@-]{0,159}"
MESSAGE = re.compile(fr"\AA [A-Za-z]{{1,24}} vulnerability in ({TOKEN}) package: ({TOKEN}), version ({TOKEN}) was found ")
VALID = re.compile(fr"{TOKEN}\Z")
MAX_BYTES = 32 * 1024 * 1024


def read(path):
    if path.stat().st_size > MAX_BYTES:
        raise ValueError("oversize")
    raw = path.read_bytes()
    return json.loads(raw), hashlib.sha256(raw).hexdigest()


def project(data, normalized, digest):
    validate_result(normalized)
    if (normalized["family"] != "dependency" or
            normalized["tool"] not in {"grype","grype-media-inspector"} or
            normalized["rawArtifactSha256"] != digest or
            normalized["counts"] != sarif_counts(data,"high")):
        raise ValueError("unbound scan")
    rows, unattributed, total = [], 0, 0
    for run_index, run in enumerate(data["runs"]):
        driver=run["tool"]["driver"]
        if driver["name"].lower() != "grype":
            raise ValueError("incorrect scanner")
        rules=driver.get("rules") or []
        for number, finding in enumerate(run.get("results") or []):
            total += 1
            if total > 5000:
                raise ValueError("row limit")
            one = {"version": "2.1.0", "runs": [{"tool":{"driver":{"rules":rules}}, "results":[finding]}]}
            bucket = sarif_counts(one, "high")
            severity = next(k for k,v in bucket.items() if k != "total" and v)
            match=MESSAGE.match((finding.get("message") or {}).get("text") or "")
            ident=finding.get("ruleId") or ""
            row={"runIndex":run_index,"resultIndex":number,"gateSeverity":severity}
            if match:
                kind,name,ver=match.groups()
                suffix="-"+name
                advisory=ident[:-len(suffix)] if ident.endswith(suffix) else ""
                if VALID.fullmatch(advisory):
                    row.update(advisory=advisory,package=name,installedVersion=ver,packageType=kind)
            if "advisory" not in row:
                unattributed+=1
            rows.append(row)
    return {"status":"partial" if unattributed else "attributed",
            "unattributedRows":unattributed,"rows":rows,"counts":normalized["counts"],
            "sarifSha256":digest,"sourceCommit":normalized["sourceCommit"]}


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--sarif",type=Path)
    p.add_argument("--normalized",type=Path,required=True)
    p.add_argument("--output",type=Path,required=True)
    p.add_argument("--not-run",action="store_true")
    a=p.parse_args()
    if a.not_run:
        result={"status":"not-run"}
    else:
        try:
            if a.sarif is None:
                raise ValueError("missing scan input")
            data,digest=read(a.sarif)
            normal,_=read(a.normalized)
            result=project(data,normal,digest)
        except (AttributeError,KeyError,OSError,ValueError,TypeError):
            result={"status":"unavailable","reason":"missing-or-unbound-scan-evidence"}
    atomic_json(a.output,{"schemaVersion":1,**result})
    print("BASE2_GRYPE_EVIDENCE",result["status"],len(result.get("rows",[])))


if __name__=="__main__":
    main()
