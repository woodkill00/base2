"""The native pilot cannot run on forks, main pushes, ready PRs, or privileged events."""
import importlib.util
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github/workflows/site-wizard-pilot.yml"


class PilotWorkflowTests(unittest.TestCase):
    def test_workflow_pinned_and_fails_closed(self):
        text = WORKFLOW.read_text(encoding="utf-8")
        spec = importlib.util.spec_from_file_location(
            "dependency_policy", ROOT / "scripts/python/validate_ci_policy.py"
        )
        policy = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(policy)
        self.assertEqual([], policy.scan_workflow(WORKFLOW.name, text, ["wizard-pilot"], "ci-policy: diagnostic-cleanup"))
        for required in (
            "  pull_request:", "github.event.pull_request.draft &&",
            "github.event.pull_request.head.repo.full_name == github.repository",
            "head.ref == '126-site-owner-lifecycle'", "contents: read",
            "persist-credentials: false", "git rev-parse HEAD",
            "uses: actions/setup-python@", "python-version: '3.12'", "python -m venv .venv",
            "site-wizard-native-preload.sh --help", "site-wizard-native-acceptance.sh --help",
            "npm ci --legacy-peer-deps --no-audit --no-fund",
            "site-wizard-native-preload.sh --run", "site-wizard-native-acceptance.sh --run",
        ):
            self.assertIn(required, text)
        self.assertLess(text.index("python -m venv .venv"), text.index("site-wizard-native-preload.sh --help"))
        self.assertLess(text.index("site-wizard-native-acceptance.sh --help"),
                        text.index("site-wizard-native-acceptance.sh --run"))
        for prohibited in ("pull_request_target", "  push:", "write-all", "secrets.", "  environment:", "continue-on-error"):
            self.assertNotIn(prohibited, text)
