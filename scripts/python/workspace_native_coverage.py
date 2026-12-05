"""Run-bound line evidence from disposable native workspace acceptance."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import tempfile


def report_path(root: Path, run: str) -> Path:
    if not re.fullmatch(r"[1-9][0-9]{0,19}-[1-9][0-9]{0,3}", run):
        raise ValueError("workspace_native_coverage_run_invalid")
    return root / ".artifacts" / "coverage" / f"workspace-native-{run}.json"


def project_files(files: dict) -> dict:
    result = {}
    for name, row in files.items():
        normalized = name.removeprefix("/workspace/")
        if not re.fullmatch(r"api/(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_-]+\.py", normalized):
            continue
        if normalized in result:
            raise ValueError("workspace_native_coverage_duplicate_path")
        values = {}
        for key in ("executed_lines", "missing_lines"):
            lines = row[key]
            if not isinstance(lines, list) or any(type(x) is not int or x < 1 for x in lines):
                raise ValueError("workspace_native_coverage_lines_invalid")
            values[key] = sorted(set(lines))
        if set(values["executed_lines"]) & set(values["missing_lines"]):
            raise ValueError("workspace_native_coverage_lines_conflict")
        result[normalized] = values
    return result


def save_report(root: Path, run: str, output: str, expected_fixtures: list[str]) -> None:
    path = report_path(root, run)
    files = project_files(json.loads(output)["files"])
    if not expected_fixtures or any(not files.get(name, {}).get("executed_lines") for name in expected_fixtures):
        raise ValueError("workspace_native_coverage_fixture_missing")
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as temporary:
        temp_path = Path(temporary.name)
        try:
            json.dump({"run": run, "files": files}, temporary, sort_keys=True)
        except BaseException:
            temp_path.unlink(missing_ok=True)
            raise
    try:
        os.replace(temp_path, path)
    finally:
        temp_path.unlink(missing_ok=True)


def read_report(root: Path, run: str) -> dict:
    report = json.loads(report_path(root, run).read_text(encoding="utf-8"))
    if report.get("run") != run:
        raise ValueError("workspace_native_coverage_run_mismatch")
    return {"files": project_files(report["files"])}
