import unittest

from grype_followup import difference, inventory


def report(*rows):
    return {"descriptor": {"name": "grype", "version": "0.121.0",
                           "db": {"status": {"valid": True, "built": "2026-12-07T00:00:00Z"}}},
            "matches": list(rows)}


def finding(advisory="CVE-2000-0001", version="1.2", severity="High"):
    return {"vulnerability": {"id": advisory, "namespace": "nvd:cpe", "severity": severity},
            "artifact": {"name": "example", "version": version, "type": "UnknownPackage",
                         "purl": f"pkg:generic/example@{version}"}}


class FollowupTest(unittest.TestCase):
    def test_unchanged(self):
        old = inventory(report(finding()))
        result = difference(old, old)
        self.assertEqual(len(result["still_reported"]), 1)
        self.assertEqual(result["no_longer_reported"], [])

    def test_disappearance_is_not_a_fix_claim(self):
        result = difference(inventory(report(finding())), inventory(report()))
        self.assertEqual(result["no_longer_reported"][0]["before"], {"high": 1})
        self.assertEqual(result["no_longer_reported"][0]["after"], {})

    def test_new_changed_and_duplicate_matches(self):
        old = inventory(report(finding(), finding()))
        current = inventory(report(finding(severity="Critical"), finding("CVE-2000-0002")))
        result = difference(old, current)
        self.assertEqual(result["changed"][0]["before"], {"high": 2})
        self.assertEqual(result["changed"][0]["after"], {"critical": 1})
        self.assertEqual(len(result["newly_reported"]), 1)

    def test_version_is_part_of_the_identity(self):
        result = difference(inventory(report(finding())), inventory(report(finding(version="1.3"))))
        self.assertEqual(len(result["newly_reported"]), 1)
        self.assertEqual(len(result["no_longer_reported"]), 1)

    def test_nonempty_ignored_matches_not_accepted(self):
        payload = report(finding())
        payload["ignoredMatches"] = [finding()]
        with self.assertRaises(ValueError):
            inventory(payload)

    def test_invalid_descriptor_not_accepted(self):
        payload = report()
        payload["descriptor"]["db"]["status"]["valid"] = False
        with self.assertRaises(ValueError):
            inventory(payload)
