"""Negative evidence checks for the Feature 126 disposable coverage adapter."""

from pathlib import Path
import xml.etree.ElementTree as ET

import pytest

from scripts.python.feature126_native_coverage import (
    combine_line_reports,
    port_from_docker,
    validate_results,
)


@pytest.mark.parametrize("binding", [
    "0.0.0.0:5432\n", "127.0.0.1:0\n", "[::1]:5432", "127.0.0.1:70000",
    "127.0.0.1:5432\n0.0.0.0:5432\n",
])
def test_only_one_private_loopback_mapping_is_allowed(binding):
    with pytest.raises(RuntimeError, match="feature126_port_not_private_loopback"):
        port_from_docker(binding)
    assert port_from_docker("127.0.0.1:49152\n") == 49152


def receipt(tmp_path: Path, *, omit=False, skipped=False, duplicate=False) -> Path:
    root = ET.Element("testsuites")
    suite = ET.SubElement(root, "testsuite")
    case = ET.SubElement(suite, "testcase", {
        "classname": "tests.test_lifecycle_release_postgres",
        "name": "test_native_release_rollback_race_and_tenant_isolation",
    })
    if skipped:
        ET.SubElement(case, "skipped")
    if duplicate:
        suite.append(case)
    if not omit:
        ET.SubElement(suite, "testcase", {
            "classname": "tests.test_site_release_local_app_postgres",
            "name": "test_native_loopback_admission_activate_and_rollback",
        })
    path = tmp_path / "receipt.xml"
    ET.ElementTree(root).write(path)
    return path


def test_receipt_must_be_exact_complete_and_never_skipped(tmp_path):
    assert validate_results(receipt(tmp_path), "release") == 2
    with pytest.raises(RuntimeError, match="scope_invalid"):
        validate_results(receipt(tmp_path, omit=True), "release")
    with pytest.raises(RuntimeError, match="scope_invalid"):
        validate_results(receipt(tmp_path, duplicate=True), "release")
    with pytest.raises(RuntimeError, match="non_green"):
        validate_results(receipt(tmp_path, skipped=True), "release")


def test_native_coverage_only_merges_code_line_evidence_without_erasing_original():
    name = "api/repositories/site_wizard.py"
    rows = (
        {"files": {name: {"executed_lines": [5], "missing_lines": [6, 7, 8]}}},
        {"files": {f"/workspace/{name}": {"executed_lines": [6, 7], "missing_lines": [5, 8]},
                   "/private/other.py": {"executed_lines": [1], "missing_lines": []}}},
    )
    assert combine_line_reports(rows) == {
        "files": {name: {"executed_lines": [5, 6, 7], "missing_lines": [8]}},
    }
