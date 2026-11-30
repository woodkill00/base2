import copy
import json
from datetime import date
import importlib.util
from pathlib import Path
import unittest


MODULE_PATH = Path(__file__).parents[1] / "python" / "validate_dependency_policy.py"


def load_module():
    spec = importlib.util.spec_from_file_location("validate_dependency_policy", MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def base_policy():
    return {
        "schemaVersion": 1,
        "severityPolicy": {
            "critical": {"blocks": True, "remediationHours": 0, "exceptionsAllowed": False},
            "high": {"blocks": True, "remediationHours": 72, "exceptionsAllowed": False},
            "moderate": {"blocks": False, "remediationHours": 720, "exceptionsAllowed": True},
            "low": {"blocks": False, "remediationHours": 2160, "exceptionsAllowed": True},
        },
        "exceptionMaximumDays": 30,
        "exceptions": [],
    }


def exception():
    return {"id": "DEP-001", "ecosystem": "npm", "package": "fixture", "advisory": "ADV-1", "severity": "moderate", "owner": "security", "rationale": "fixture", "mitigation": "disabled path", "approvedBy": "owner", "reviewOn": "2026-08-25", "expiresOn": "2026-09-01"}


class DependencyPolicyTests(unittest.TestCase):
    def test_october_30_security_consumers_are_patched(self):
        root = MODULE_PATH.parents[2]
        lock = json.loads((root / 'react-app/package-lock.json').read_text())
        versions = [entry['version'] for name, entry in lock['packages'].items()
                    if name.endswith('node_modules/undici')]
        self.assertTrue(versions)
        for version in versions:
            self.assertGreaterEqual(tuple(map(int, version.split('.'))), (7, 30, 1))
        self.assertIn('opentelemetry-api==1.45.2', (root / 'api/requirements.txt').read_text())
        dockerfile = (root / 'api/Dockerfile.media-inspector').read_text()
        self.assertIn('python@sha256:c6ecb2f3c3dc85a75350f36560e1f49d35d6a9f7ce11fd775bd6834a69a9a0e1', dockerfile)
        self.assertIn('cgr.dev/chainguard/wolfi-base@sha256:73f2cab0f11208427595d4bdd784046bc4116ef7cc52f0c1b48b6b7f820288d5', dockerfile)
        self.assertNotIn('cgr.dev/chainguard/python', dockerfile)

    def test_october_security_pins_cover_api_inspector_and_frontend(self):
        root = MODULE_PATH.parents[2]
        for path in ('api/requirements.in', 'api/requirements.txt',
                     'api/requirements-media-inspector.txt'):
            self.assertRegex((root / path).read_text(), r'(?im)^pillow==13\.0\.0(?:\s|$)')
            self.assertIn('pypdf==6.21.4', (root / path).read_text())
        self.assertIn('certifi==2026.10.19', (root / 'api/requirements.txt').read_text())
        for path in ('digital_ocean/requirements.txt', 'digital_ocean/requirements.lock'):
            self.assertRegex((root / path).read_text(), r'(?im)^pillow==13\.0\.0(?:\s|$)')
        self.assertIn('certifi==2026.10.19', (root / 'digital_ocean/requirements.lock').read_text())
        lock = json.loads((root / 'react-app/package-lock.json').read_text())
        self.assertEqual('6.4.5', lock['packages']['node_modules/vite']['version'])
        for name in ('storybook', '@storybook/core'):
            self.assertEqual('8.6.19', lock['packages'][f'node_modules/{name}']['version'])
        for name in ('vitest', '@vitest/mocker', '@vitest/coverage-istanbul'):
            self.assertEqual('4.1.12', lock['packages'][f'node_modules/{name}']['version'])
        redirects = [entry['version'] for name, entry in lock['packages'].items()
                     if name.endswith('node_modules/follow-redirects')]
        self.assertTrue(redirects)
        self.assertTrue(all(tuple(map(int, version.split('.'))) >= (1, 16, 2)
                            for version in redirects))
        self.assertIn('pyasn1==0.6.5', (root / 'api/requirements.txt').read_text())
        storybook_docgen = lock['packages']['node_modules/@joshwooding/vite-plugin-react-docgen-typescript']
        self.assertNotIn('glob', storybook_docgen['dependencies'])
        estree = lock['packages']['node_modules/@typescript-eslint/typescript-estree']
        self.assertTrue(tuple(map(int, estree['version'].split('.'))) >= (8, 74, 0))
        self.assertRegex((root / 'api/requirements-media-inspector.txt').read_text(),
                         r'pypdf==6\.21\.4\s+\\\s+--hash=sha256:[a-f0-9]{64}')
        inspector = (root / 'api/requirements-media-inspector.txt').read_text()
        self.assertRegex(inspector, r'pillow==13\.0\.0\s+\\\s+--hash=sha256:[a-f0-9]{64}')

    @classmethod
    def setUpClass(cls):
        cls.validator = load_module()

    def test_accepts_policy_without_exceptions(self):
        self.assertEqual([], self.validator.validate(base_policy(), today=date(2026, 8, 24)))

    def test_rejects_nonblocking_high_policy(self):
        candidate = base_policy()
        candidate["severityPolicy"]["high"]["blocks"] = False
        self.assertTrue(any("high" in item for item in self.validator.validate(candidate)))

    def test_rejects_high_exception(self):
        candidate = base_policy()
        item = exception()
        item["severity"] = "high"
        candidate["exceptions"] = [item]
        self.assertTrue(any("forbidden severity" in finding for finding in self.validator.validate(candidate, today=date(2026, 8, 24))))

    def test_rejects_ownerless_expired_exception(self):
        candidate = base_policy()
        item = exception()
        item["owner"] = ""
        item["expiresOn"] = "2026-08-23"
        candidate["exceptions"] = [item]
        findings = self.validator.validate(candidate, today=date(2026, 8, 24))
        self.assertTrue(any("lacks owner" in finding for finding in findings))
        self.assertTrue(any("expired" in finding for finding in findings))

    def test_rejects_overlong_or_overdue_exception(self):
        candidate = base_policy()
        item = exception()
        item["reviewOn"] = "2026-08-23"
        item["expiresOn"] = "2026-10-01"
        candidate["exceptions"] = [item]
        findings = self.validator.validate(candidate, today=date(2026, 8, 24))
        self.assertTrue(any("overdue" in finding for finding in findings))
        self.assertTrue(any("maximum duration" in finding for finding in findings))


if __name__ == "__main__":
    unittest.main()
