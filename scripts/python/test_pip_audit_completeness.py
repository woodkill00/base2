"""Offline fail-closed pip-audit completeness checks against pinned lock files."""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import security_result_adapter as adapter


COMMIT = "41de44abd3f4449df59fd8f1a305b38a96cdeb36"
REPO = Path(__file__).resolve().parents[2]
SCRIPT = Path(adapter.__file__).resolve()


def resolved(name="Pillow", version="13.0.0", vulns=None):
    return {"name": name, "version": version, "vulns": [] if vulns is None else vulns}


def report(*dependencies):
    return {"dependencies": list(dependencies), "fixes": []}


def normalized(payload, required_pins=None):
    raw = json.dumps(payload, sort_keys=True).encode()
    result = adapter.normalize("dependency", "pip-audit", payload, raw,
                               "pip-audit-api", COMMIT, required_pins=required_pins)
    return result, raw


class PipAuditCompletenessTests(unittest.TestCase):
    def test_empty_report_is_valid_only_for_empty_expected_set(self):
        self.assertEqual(adapter.pip_counts(report()), adapter.empty_counts())
        self.assertEqual(adapter.pip_counts(report(), {}), adapter.empty_counts())
        with self.assertRaisesRegex(ValueError, "missing=.*pillow"):
            adapter.pip_counts(report(), {"pillow": adapter.pip_version("13.0.0")})

    def test_resolved_clean_report_preserves_schema_and_digest(self):
        result, raw = normalized(report(resolved()))
        self.assertEqual(set(result), {"schemaVersion", "family", "tool", "sourceCommit",
                                       "rawArtifactSha256", "status", "counts"})
        self.assertEqual(result["schemaVersion"], 1)
        self.assertEqual(result["rawArtifactSha256"], hashlib.sha256(raw).hexdigest())
        self.assertEqual(result["status"], "passed")
        self.assertEqual(result["counts"], adapter.empty_counts())

    def test_actual_formatter_skipped_record_is_rejected(self):
        # pip-audit 2.10.1 JsonFormat._format_dep emits these two keys for skips.
        with self.assertRaisesRegex(ValueError, "skipped or unresolved.*pillow"):
            adapter.pip_counts(report({"name": "pillow", "skip_reason": "private URL omitted"}))

    def test_skip_field_never_becomes_clean_even_with_vulns(self):
        for value in (None, "", "not found", False):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, "skipped or unresolved"):
                    adapter.pip_counts(report(dict(resolved(), skip_reason=value)))

    def test_malformed_dependency_rows(self):
        for row in (None, [], {}, {"name": "pillow", "version": "13.0.0"},
                    {"name": "pillow", "vulns": []}, resolved(version="not-a-version"),
                    resolved(name=""), resolved(name="pillow!"), resolved(vulns={}),
                    dict(resolved(), vulns=None), resolved(vulns="[]")):
            with self.subTest(row=row):
                with self.assertRaises(ValueError):
                    adapter.pip_counts(report(row))

    def test_malformed_payload(self):
        for payload in (None, [], {}, {"dependencies": {}}, {"dependencies": None},
                        {"dependencies": [], "fixes": None}):
            with self.subTest(payload=payload):
                with self.assertRaises(ValueError):
                    adapter.pip_counts(payload)

    def test_malformed_vulnerability_identity(self):
        for vulnerability in (None, {}, {"id": ""}, {"id": []},
                              {"id": "GHSA-rr9w-vmjp-9cg9", "aliases": None},
                              {"id": "GHSA-rr9w-vmjp-9cg9", "fix_versions": "13.1.0"}):
            with self.subTest(vulnerability=vulnerability):
                with self.assertRaises(ValueError):
                    adapter.pip_counts(report(resolved(vulns=[vulnerability])))

    def test_advisory_with_no_severity_remains_unknown_and_blocking(self):
        row = resolved(vulns=[{"id": "GHSA-rr9w-vmjp-9cg9", "fix_versions": [],
                               "aliases": ["CVE-2026-137940"]}])
        result, _ = normalized(report(row))
        self.assertEqual(result["counts"]["unknown"], 1)
        self.assertEqual(result["status"], "failed")

    def test_existing_severity_threshold_unchanged(self):
        for severity, expected in (("critical", "failed"), ("high", "failed"),
                                   ("unknown", "failed"), ("moderate", "passed"),
                                   ("low", "passed"), ("medium", "passed")):
            with self.subTest(severity=severity):
                payload = report(resolved(vulns=[{"id": "GHSA-rr9w-vmjp-9cg9",
                                                   "severity": severity, "fix_versions": []}]))
                result, _ = normalized(payload)
                self.assertEqual(result["status"], expected)
                self.assertEqual(result["counts"]["total"], 1)

    def test_duplicate_names_use_pep503_canonical_identity(self):
        with self.assertRaisesRegex(ValueError, "duplicate pip-audit dependency"):
            adapter.pip_counts(report(resolved("my_package"), resolved("My.Package")))

    def test_lock_coverage_missing_wrong_version_and_unpinned_extra_fail(self):
        pins = {"pillow": adapter.pip_version("13.0.0"),
                "my-package": adapter.pip_version("1.2.0")}
        clean = report(resolved(), resolved("My_Package", "1.2"))
        self.assertEqual(adapter.pip_counts(clean, pins), adapter.empty_counts())
        for payload, error in (
            (report(resolved()), "missing=.*my-package"),
            (report(resolved(version="13.1.0.dev0"), resolved("my-package", "1.2")),
             "version_mismatch=.*pillow"),
            (report(*clean["dependencies"], resolved("extra", "1.0")), "unexpected=.*extra"),
        ):
            with self.subTest(error=error):
                with self.assertRaisesRegex(ValueError, error):
                    adapter.pip_counts(payload, pins)

    def test_actual_api_and_django_locks_are_fully_supported(self):
        for relative in ("api/requirements.txt", "django/requirements.txt"):
            with self.subTest(lock=relative):
                pins = adapter.pip_requirement_pins(REPO / relative)
                self.assertGreater(len(pins), 0)
                clean = report(*(resolved(name, str(version)) for name, version in pins.items()))
                self.assertEqual(adapter.pip_counts(clean, pins), adapter.empty_counts())
                omitted = deepcopy(clean)
                omitted["dependencies"].pop()
                with self.assertRaisesRegex(ValueError, "missing="):
                    adapter.pip_counts(omitted, pins)
                wrong = deepcopy(clean)
                wrong["dependencies"][0]["version"] = "9999.0"
                with self.assertRaisesRegex(ValueError, "version_mismatch="):
                    adapter.pip_counts(wrong, pins)

    def test_lock_parser_rejects_unsupported_syntax_without_dropping_lines(self):
        unsupported = ("pillow", "pillow>=13.0.0", "pillow==13.*", "-r more.txt",
                       "--extra-index-url=https://example.invalid/simple",
                       "pillow @ https://example.invalid/pillow.whl",
                       "pillow==13.0.0; python_version >= '3.12'",
                       "pillow==13.0.0 --hash=sha256:abc", "pillow[bad!]==13.0.0",
                       "pillow==13.0.0\nPillow==13.0.0")
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "requirements.txt"
            for content in unsupported:
                with self.subTest(content=content):
                    path.write_text(content + "\n")
                    with self.assertRaises(ValueError):
                        adapter.pip_requirement_pins(path)
            path.write_text("# pinned lock\nCoverage[toml]==7.16.0\n    # via pytest-cov\n")
            self.assertEqual(adapter.pip_requirement_pins(path),
                             {"coverage": adapter.pip_version("7.16.0")})

    def test_cli_requires_lock_and_rejects_duplicate_json_fields(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            raw, lock, output = path / "raw.json", path / "requirements.txt", path / "result.json"
            lock.write_text("pillow==13.0.0\n")
            raw.write_text(json.dumps(report(resolved())))
            command = [sys.executable, str(SCRIPT), "--family", "dependency", "--format",
                       "pip-audit", "--tool", "pip-audit-api", "--source-commit", COMMIT,
                       "--input", str(raw), "--output", str(output)]
            run = subprocess.run(command, capture_output=True, text=True)
            self.assertNotEqual(run.returncode, 0)
            self.assertFalse(output.exists())
            raw.write_text('{"dependencies":[{"name":"pillow","version":"13.0.0",'
                           '"vulns":[{"id":"GHSA-rr9w-vmjp-9cg9"}],"vulns":[]}]}')
            run = subprocess.run(command + ["--pip-requirements", str(lock)],
                                 capture_output=True, text=True)
            self.assertNotEqual(run.returncode, 0)
            self.assertIn("duplicate pip-audit JSON field", run.stderr)
            self.assertFalse(output.exists())
            raw.write_text(json.dumps(report(resolved())))
            run = subprocess.run(command + ["--pip-requirements", str(lock)],
                                 capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertEqual(json.loads(output.read_text())["status"], "passed")


if __name__ == "__main__":
    unittest.main()
