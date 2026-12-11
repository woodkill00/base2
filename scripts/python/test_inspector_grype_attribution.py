import json

import pytest

from inspector_grype_attribution import Unattributed, project
from security_result_adapter import sarif_counts


def test_match_instances_bind_to_gate_without_retaining_paths():
    rule = {
        "id": "CVE-2099-00001-demo",
        "properties": {"security-severity": "7.8"},
    }
    versions = ("1.0-2", "1.0-3")
    sarif = {"version": "2.1.0", "runs": [{
        "tool": {"driver": {"name": "Grype", "version": "0.121.0", "rules": [rule]}},
        "results": [{
            "ruleId": rule["id"],
            "level": "note",
            "message": {"text": f"A Low vulnerability in deb package: demo, version {v} was found /DONT_SAVE"},
        } for v in versions],
    }]}
    raw = {
        "descriptor": {"name": "grype", "version": "0.121.0",
                       "db": {"built": "2026-12-03T06:27:31Z", "path": "/DONT_SAVE"}},
        "matches": [{
            "vulnerability": {"id": "CVE-2099-00001", "namespace": "ubuntu:distro:ubuntu:24.04",
                              "fix": {"state": "fixed", "versions": ["1.0-4"]}},
            "artifact": {"name": "demo", "version": v, "type": "deb"},
        } for v in versions],
    }
    source, sha = "a" * 40, "b" * 64
    norm = {"schemaVersion": 1, "family": "dependency", "tool": "grype-media-inspector",
            "sourceCommit": source, "rawArtifactSha256": sha,
            "status": "failed", "counts": sarif_counts(sarif, "high")}
    report = project(sarif, raw, norm, sha, source)
    assert report["counts"]["high"] == 2
    assert [row["version"] for row in report["rows"]] == list(versions)
    assert all(row["fixVersions"] == ["1.0-4"] for row in report["rows"])
    assert report["database"] == {"built": "2026-12-03T06:27:31Z"}
    assert "DONT_SAVE" not in json.dumps(report)
    raw["matches"].reverse()
    with pytest.raises(Unattributed, match="result-package-instance-mismatch"):
        project(sarif, raw, norm, sha, source)
