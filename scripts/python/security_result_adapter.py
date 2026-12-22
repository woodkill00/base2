#!/usr/bin/env python3
"""Normalize scanner output into one integrity-bound, fail-closed result."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from packaging.version import Version


FAMILIES = {"secret", "sast", "dependency", "sbom", "provenance", "image", "dast", "iac"}
SEVERITIES = ("critical", "high", "moderate", "low", "unknown")
COMMIT = re.compile(r"^[0-9a-f]{40}$")


def empty_counts() -> dict[str, int]:
    return {**{severity: 0 for severity in SEVERITIES}, "total": 0}


def add(counts: dict[str, int], severity: str, amount: int = 1) -> None:
    normalized = severity.lower() if isinstance(severity, str) else "unknown"
    if normalized == "medium":
        normalized = "moderate"
    if normalized not in SEVERITIES:
        normalized = "unknown"
    counts[normalized] += amount
    counts["total"] += amount


def sarif_counts(payload: dict, default_severity: str, forced_severity: str | None = None) -> dict[str, int]:
    if payload.get("version") != "2.1.0" or not isinstance(payload.get("runs"), list):
        raise ValueError("invalid SARIF payload")
    counts = empty_counts()
    for run in payload["runs"]:
        if not isinstance(run, dict) or not isinstance(run.get("results", []), list):
            raise ValueError("invalid SARIF run")
        rules = ((run.get("tool") or {}).get("driver") or {}).get("rules", [])
        if not isinstance(rules, list) or any(not isinstance(rule, dict) for rule in rules):
            raise ValueError("invalid SARIF rules")
        rules_by_id = {rule["id"]: rule for rule in rules if "id" in rule}
        for result in run.get("results", []):
            if not isinstance(result, dict):
                raise ValueError("invalid SARIF result")
            if forced_severity:
                add(counts, forced_severity)
                continue
            rule = rules_by_id.get(result.get("ruleId"), {})
            index = result.get("ruleIndex")
            if index is not None:
                if type(index) is not int or not 0 <= index < len(rules):
                    raise ValueError("invalid SARIF rule index")
                if rule and rule != rules[index]:
                    raise ValueError("inconsistent SARIF rule reference")
                rule = rules[index]
            scores = []
            for entry in (rule, result):
                properties = entry.get("properties") or {}
                if not isinstance(properties, dict):
                    raise ValueError("invalid SARIF properties")
                score = properties.get("security-severity")
                if score is not None:
                    try:
                        value = float(score)
                    except (TypeError, ValueError) as exc:
                        raise ValueError("invalid SARIF security severity") from exc
                    if isinstance(score, bool) or not math.isfinite(value) or not 0 <= value <= 10:
                        raise ValueError("invalid SARIF security severity")
                    scores.append(value)
            if scores:
                value = max(scores)
                severity = "critical" if value >= 9 else "high" if value >= 7 else "moderate" if value >= 4 else "low"
            else:
                severity = {"error": "high", "warning": "moderate", "note": "low", "none": "low"}.get(result.get("level"), default_severity)
            add(counts, severity)
    return counts


def npm_counts(payload: dict) -> dict[str, int]:
    vulnerabilities = (payload.get("metadata") or {}).get("vulnerabilities")
    if not isinstance(vulnerabilities, dict):
        raise ValueError("invalid npm audit payload")
    counts = empty_counts()
    for severity in SEVERITIES:
        value = vulnerabilities.get(severity if severity != "moderate" else "moderate", 0)
        if not isinstance(value, int) or value < 0:
            raise ValueError("invalid npm audit count")
        add(counts, severity, value)
    return counts


PIP_PACKAGE = r"[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?"
PIP_PIN = re.compile(rf"({PIP_PACKAGE})(?:\[{PIP_PACKAGE}(?:,{PIP_PACKAGE})*\])?==([^\s;#]+)")
PIP_ADVISORY = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:+-]{0,127}")


def pip_name(value: object) -> str:
    if not isinstance(value, str) or len(value) > 128 or not re.fullmatch(PIP_PACKAGE, value):
        raise ValueError("invalid pip-audit dependency name")
    return re.sub(r"[-_.]+", "-", value).lower()


def pip_version(value: object) -> Version:
    # pip-audit itself installs packaging; only its adapter uses this import.
    from packaging.version import InvalidVersion, Version

    if not isinstance(value, str) or not 0 < len(value) <= 128 or value != value.strip():
        raise ValueError("invalid pip-audit dependency version")
    try:
        return Version(value)
    except InvalidVersion as exc:
        raise ValueError("invalid pip-audit dependency version") from exc


def pip_requirement_pins(path: Path) -> dict[str, Version]:
    """Read the current flat pip-compile locks, refusing unknown lock syntax."""
    pins: dict[str, Version] = {}
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        match = PIP_PIN.fullmatch(line)
        if not match:
            raise ValueError(f"unsupported pip-audit lock syntax at line {line_no}")
        name, version = pip_name(match[1]), pip_version(match[2])
        if name in pins:
            raise ValueError(f"duplicate pip-audit lock pin: {name}")
        pins[name] = version
    return pins


def pip_unique_object(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate pip-audit JSON field")
        result[key] = value
    return result


def pip_counts(payload: dict, required_pins: dict[str, Version] | None = None) -> dict[str, int]:
    if not isinstance(payload, dict):
        raise ValueError("invalid pip-audit payload")
    dependencies = payload.get("dependencies")
    if not isinstance(dependencies, list) or ("fixes" in payload and not isinstance(payload["fixes"], list)):
        raise ValueError("invalid pip-audit payload")
    counts = empty_counts()
    resolved: dict[str, Version] = {}
    for dependency in dependencies:
        if not isinstance(dependency, dict):
            raise ValueError("invalid pip-audit dependency")
        name = pip_name(dependency.get("name"))
        if "skip_reason" in dependency:
            # Never disclose the raw skip reason (which may contain a URL).
            raise ValueError(f"pip-audit dependency skipped or unresolved: {name}")
        version = pip_version(dependency.get("version"))
        vulnerabilities = dependency.get("vulns")
        if not isinstance(vulnerabilities, list):
            raise ValueError(f"missing or invalid pip-audit vulnerability list: {name}")
        if name in resolved:
            raise ValueError(f"duplicate pip-audit dependency: {name}")
        resolved[name] = version
        for vulnerability in vulnerabilities:
            if not isinstance(vulnerability, dict):
                raise ValueError(f"invalid pip-audit vulnerability: {name}")
            advisory = vulnerability.get("id")
            if not isinstance(advisory, str) or not PIP_ADVISORY.fullmatch(advisory):
                raise ValueError(f"invalid pip-audit advisory identity: {name}")
            aliases = vulnerability.get("aliases", [])
            if not isinstance(aliases, list) or any(not isinstance(alias, str) for alias in aliases):
                raise ValueError(f"invalid pip-audit advisory aliases: {name}")
            fixes = vulnerability.get("fix_versions", [])
            if not isinstance(fixes, list) or any(not isinstance(fix, str) for fix in fixes):
                raise ValueError(f"invalid pip-audit fix versions: {name}")
            severity = vulnerability.get("severity", "unknown")
            # pip-audit commonly omits severity; an unresolved advisory is never silently green.
            add(counts, severity if severity != "unknown" or aliases else "unknown")
    if required_pins is not None:
        missing = sorted(required_pins.keys() - resolved.keys())
        unexpected = sorted(resolved.keys() - required_pins.keys())
        mismatched = sorted(
            name for name in required_pins.keys() & resolved.keys()
            if required_pins[name] != resolved[name]
        )
        if missing or unexpected or mismatched:
            def summarize(names: list[str]) -> str:
                return ",".join(names[:8]) + (f",+{len(names) - 8} more" if len(names) > 8 else "")
            raise ValueError(
                "pip-audit lock coverage mismatch: "
                f"missing={summarize(missing)}; unexpected={summarize(unexpected)}; "
                f"version_mismatch={summarize(mismatched)}"
            )
    return counts

def integrity_counts(family: str, payload: dict) -> dict[str, int]:
    if family == "sbom":
        if payload.get("bomFormat") != "CycloneDX" or not isinstance(payload.get("components"), list):
            raise ValueError("invalid CycloneDX payload")
    else:
        subjects = payload.get("subject")
        if not isinstance(subjects, list) or not subjects or not isinstance(payload.get("predicateType"), str):
            raise ValueError("invalid SLSA provenance payload")
        for subject in subjects:
            digest = (subject.get("digest") or {}).get("sha256") if isinstance(subject, dict) else None
            if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
                raise ValueError("invalid provenance subject digest")
    return empty_counts()


def zap_counts(payload: dict) -> dict[str, int]:
    sites = payload.get("site")
    if not isinstance(sites, list):
        raise ValueError("invalid ZAP payload")
    counts = empty_counts()
    mapping = {"4": "critical", "3": "high", "2": "moderate", "1": "low", "0": "low"}
    for site in sites:
        alerts = site.get("alerts", []) if isinstance(site, dict) else None
        if not isinstance(alerts, list):
            raise ValueError("invalid ZAP site")
        for alert in alerts:
            add(counts, mapping.get(str(alert.get("riskcode")), "unknown"))
    return counts


def checkov_counts(payload: dict) -> dict[str, int]:
    failed = (payload.get("results") or {}).get("failed_checks")
    if not isinstance(failed, list):
        raise ValueError("invalid Checkov payload")
    counts = empty_counts()
    for finding in failed:
        add(counts, (finding.get("severity") or "high") if isinstance(finding, dict) else "high")
    return counts


def validate_result(result: dict) -> None:
    expected = {"schemaVersion", "family", "tool", "sourceCommit", "rawArtifactSha256", "status", "counts"}
    if set(result) != expected or result.get("schemaVersion") != 1:
        raise ValueError("invalid normalized result fields")
    if result.get("family") not in FAMILIES or result.get("status") not in {"passed", "failed"}:
        raise ValueError("invalid normalized result identity")
    if not COMMIT.fullmatch(result.get("sourceCommit", "")) or not re.fullmatch(r"[0-9a-f]{64}", result.get("rawArtifactSha256", "")):
        raise ValueError("invalid normalized result digest")
    counts = result.get("counts")
    if not isinstance(counts, dict) or set(counts) != {*SEVERITIES, "total"}:
        raise ValueError("invalid normalized result counts")
    if any(not isinstance(value, int) or value < 0 for value in counts.values()) or counts["total"] != sum(counts[item] for item in SEVERITIES):
        raise ValueError("inconsistent normalized result counts")


def normalize(
    family: str, format_name: str, payload: dict, raw: bytes, tool: str, source_commit: str,
    *, required_pins: dict[str, Version] | None = None,
) -> dict:
    if family not in FAMILIES or not COMMIT.fullmatch(source_commit):
        raise ValueError("invalid family or source commit")
    if not isinstance(tool, str) or not tool or len(tool) > 80:
        raise ValueError("invalid tool name")
    if format_name == "sarif":
        defaults = {"secret": "critical", "sast": "high", "dependency": "high", "image": "high", "iac": "high"}
        counts = sarif_counts(payload, defaults.get(family, "unknown"), {"secret": "critical", "sast": "high"}.get(family))
    elif format_name == "npm-audit":
        counts = npm_counts(payload)
    elif format_name == "pip-audit":
        counts = pip_counts(payload, required_pins)
    elif format_name in {"cyclonedx", "slsa"}:
        counts = integrity_counts(family, payload)
    elif format_name == "zap":
        counts = zap_counts(payload)
    elif format_name == "checkov":
        counts = checkov_counts(payload)
    else:
        raise ValueError("unsupported scanner format")
    result = {
        "schemaVersion": 1,
        "family": family,
        "tool": tool,
        "sourceCommit": source_commit,
        "rawArtifactSha256": hashlib.sha256(raw).hexdigest(),
        "status": "failed" if counts["critical"] or counts["high"] or counts["unknown"] else "passed",
        "counts": counts,
    }
    validate_result(result)
    return result


def validate_policy(policy: dict) -> None:
    if policy.get("schemaVersion") != 1 or policy.get("blockingSeverities") != ["critical", "high"]:
        raise ValueError("invalid security adapter policy")
    families = policy.get("families")
    if not isinstance(families, dict) or set(families) != FAMILIES:
        raise ValueError("security adapter policy must define every family exactly once")
    for family, entry in families.items():
        if set(entry) != {"format", "activation"} or not all(isinstance(value, str) and value for value in entry.values()):
            raise ValueError(f"invalid adapter policy for {family}")
    required = {"secret", "sast", "dependency", "sbom"}
    if {family for family, entry in families.items() if entry["activation"] == "required-ci"} != required:
        raise ValueError("invalid required CI adapter family set")


def atomic_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--policy-check", action="store_true")
    parser.add_argument("--family", choices=sorted(FAMILIES))
    parser.add_argument("--format")
    parser.add_argument("--tool")
    parser.add_argument("--source-commit")
    parser.add_argument("--input", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--pip-requirements", type=Path)
    args = parser.parse_args()
    repo = Path(__file__).resolve().parents[2]
    if args.policy_check:
        validate_policy(json.loads((repo / "scripts/config/security-adapter-policy.json").read_text(encoding="utf-8")))
        print("Security adapter policy: PASS")
        return 0
    if not all((args.family, args.format, args.tool, args.source_commit, args.input, args.output)):
        parser.error("normalization requires family, format, tool, source commit, input, and output")
    if (args.format == "pip-audit") != (args.pip_requirements is not None):
        parser.error("--pip-requirements is required for pip-audit and only valid with that format")
    raw = args.input.read_bytes()
    if args.format == "pip-audit":
        payload = json.loads(raw, object_pairs_hook=pip_unique_object)
        required_pins = pip_requirement_pins(args.pip_requirements)
    else:
        payload, required_pins = json.loads(raw), None
    result = normalize(args.family, args.format, payload, raw, args.tool, args.source_commit,
                       required_pins=required_pins)
    atomic_json(args.output, result)
    print(f"{args.family}: {result['status'].upper()}")
    return 0 if result["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
