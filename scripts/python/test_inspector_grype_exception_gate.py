import unittest
from datetime import datetime, timezone

from inspector_grype_exception_gate import EXPIRY, NAMES, RULES, classify


class TestInspectorExceptionGate(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 8, tzinfo=timezone.utc)
        self.r = {
            "status": "attributed", "grypeVersion": "0.121.0",
            "counts": {"critical": 3, "high": 1, "moderate": 0,
                       "low": 0, "unknown": 0, "total": 4},
            "rows": [],
        }
        self.s = {"ignoredMatches": [], "matches": []}
        self.p = {"coverageComplete": True, "unresolved": [], "linked": []}
        for advisory, (pkg, severity, fixed, versions) in RULES.items():
            version, _ = NAMES[pkg]
            self.r["rows"].append({
                "resultIndex": len(self.r["rows"]), "advisory": advisory,
                "package": pkg, "gateSeverity": severity, "fixState": fixed,
                "fixVersions": versions, "namespace": "nvd:cpe", "version": version,
                "matchers": ["stock-matcher"], "packageType": "UnknownPackage",
            })
            self.s["matches"].append({"artifact": {
                "purl": f"pkg:generic/{pkg}@{version}",
                "locations": [{"path": "/usr/local/share/base2/alpine-native.bom.json"}],
            }})
        for pkg, (version, hashed) in NAMES.items():
            for binary in ("ffmpeg", "ffprobe"):
                self.p["linked"].append({
                    "name": pkg, "binary": binary, "archive": f"{pkg}.a",
                    "version": version, "purl": f"pkg:generic/{pkg}@{version}",
                    "archiveSha256": hashed,
                })

    def verdict(self, now=None, raw=2, norm=1):
        return classify(self.r, self.p, self.s, raw, norm, now or self.now)

    def test_only_reviewed_scope(self):
        result = self.verdict()
        self.assertEqual(result["rawBlockingCount"], 4)
        self.assertEqual(len(result["excepted"]), 4)
        self.assertFalse(result["blocking"])

    def test_expiration(self):
        self.assertEqual(len(self.verdict(now=EXPIRY)["blocking"]), 4)

    def test_changed_identity(self):
        self.r["rows"][1]["namespace"] = "nvd:other"
        self.p["linked"][-1]["archiveSha256"] = "0" * 64
        self.assertEqual(len(self.verdict()["blocking"]), 2)

    def test_new_advisory(self):
        self.r["rows"][0]["advisory"] = "CVE-2000-0001"
        self.assertEqual(len(self.verdict()["blocking"]), 1)

    def test_scanner_error_is_not_a_finding(self):
        for raw, norm in ((1, 1), (0, 1), (2, 0), (2, 3)):
            with self.subTest(raw=raw, norm=norm), self.assertRaises(ValueError):
                self.verdict(raw=raw, norm=norm)

    def test_hidden_findings_not_accepted(self):
        self.s["ignoredMatches"] = [{}]
        with self.assertRaises(ValueError):
            self.verdict()

    def test_missing_archive_provenance_is_fail_closed(self):
        self.p["coverageComplete"] = False
        with self.assertRaises(ValueError):
            self.verdict()


if __name__ == "__main__":
    unittest.main()
