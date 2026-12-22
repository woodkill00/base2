"""Exercise the actual first verdict step without starting Actions or a browser."""
import os
from pathlib import Path
import subprocess
import unittest

import yaml
from visual_runner_route import classify, observed_profile, PROFILES
from visual_workflow_contract import audit, WorkflowLoader, PREFIX

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / '.github/workflows/release-process-contract.yml'

class ReleaseWiringTests(unittest.TestCase):
    def test_only_qualified_profiles_can_route_and_rollover_is_diagnostic(self):
        for (image, kernel), provider in PROFILES.items():
            with self.subTest(provider=provider):
                host = dict(os='ubuntu', osVersion='24.04', architecture='x86_64',
                            image=image, kernel=kernel)
                self.assertEqual(classify(host), provider)
                for replaced in (dict(host, image='20261220.31.1'),
                                 dict(host, kernel=kernel.replace('1018','1019').replace('1020','1021'))):
                    self.assertIsNone(classify(replaced))
                    self.assertEqual(observed_profile(replaced), replaced)
                self.assertEqual(observed_profile(dict(host, image='unexpected user data'))['image'],
                                 'unavailable')

    def test_operations_image_retention_obeys_real_workflow_policy(self):
        workflow = ROOT / '.github/workflows/ci-frontend.yml'
        config = yaml.load(workflow.read_text(), Loader=WorkflowLoader)
        self.assertEqual(audit(workflow.name, config), [])
        retain = next(step for step in config['jobs']['frontend']['steps']
                      if step.get('id') == 'operations-retain-images')
        self.assertTrue(retain['if'].startswith(PREFIX))
        self.assertIn("steps.operations_hc_acceptance.outcome == 'failure'", retain['if'])
        # Restore the failing GitHub expression; the real audit must reject it.
        retain['if'] = retain['if'][len(PREFIX):-1]
        self.assertTrue(any('must not bypass preflight failure' in reason
                            for reason in audit(workflow.name, config)))

    def test_actual_required_release_router_precedes_both_policies(self):
        config = yaml.load(WORKFLOW.read_text(), Loader=WorkflowLoader)
        self.assertEqual(audit(WORKFLOW.name, config), [])
        steps = config['jobs']['required-complete-execution']['steps']
        ids = [step.get('id') for step in steps]
        router, runner, visual = (ids.index(name) for name in
                                  ('visual-runner-preflight', 'runner-version-policy', 'visual-policy'))
        self.assertLess(router, runner)
        self.assertLess(runner, visual)
        # Recreate the real regression: runner-policy work before the shared
        # router must remain rejected by the unchanged workflow contract.
        steps.insert(router, steps.pop(runner))
        self.assertIn('required-complete-execution: setup or work appears before the shared router',
                      audit(WORKFLOW.name, config))

    def test_actual_required_verdict_rejects_missing_policy_and_failed_gate(self):
        jobs = yaml.safe_load(WORKFLOW.read_text())['jobs']
        execute, verdict = jobs['required-complete-execution'], jobs['required-release-verdict']
        self.assertEqual(verdict['name'], 'Base2 required full release verdict')
        self.assertEqual(verdict['needs'], ['required-complete-execution'])
        self.assertIn('always()', verdict['if'])
        self.assertEqual(execute['outputs']['visual-policy-passed'],
                         '${{ steps.visual-policy.outputs.passed }}')
        self.assertEqual(execute['outputs']['runner-version-policy-passed'],
                         '${{ steps.runner-version-policy.outputs.passed }}')
        runner = next(step for step in execute['steps'] if step.get('id') == 'runner-version-policy')
        self.assertNotIn('if', runner)
        self.assertNotIn('continue-on-error', runner)
        self.assertIn('set -euo pipefail', runner['run'])
        self.assertTrue(runner['run'].splitlines()[-1].startswith("printf 'passed=true"))
        policy = next(step for step in execute['steps'] if step.get('id') == 'visual-policy')
        self.assertNotIn('if', policy)
        self.assertNotIn('continue-on-error', policy)
        self.assertIn('set -euo pipefail', policy['run'])
        self.assertTrue(policy['run'].splitlines()[-1].startswith("printf 'passed=true"))
        first = verdict['steps'][0]
        self.assertNotIn('if', first)
        self.assertNotIn('continue-on-error', first)
        self.assertEqual(first['env']['VISUAL_POLICY_PASSED'],
                         '${{ needs.required-complete-execution.outputs.visual-policy-passed }}')
        self.assertEqual(first['env']['RUNNER_VERSION_POLICY_PASSED'],
                         '${{ needs.required-complete-execution.outputs.runner-version-policy-passed }}')
        # Execute the actual first verdict shell step for every combination:
        # only a successful gate and BOTH explicit true markers may pass.
        for gate in ('success', 'failure', 'skipped', 'cancelled'):
            for runner_marker in ('true', '', 'false'):
                for visual_marker in ('true', '', 'false'):
                    with self.subTest(gate=gate, runner=runner_marker, visual=visual_marker):
                        success = gate == 'success' and runner_marker == visual_marker == 'true'
                        result = subprocess.run(
                            ['/bin/bash', '-c', first['run']], check=False,
                            capture_output=True, text=True, timeout=5,
                            env={**os.environ, 'GATE_RESULT': gate,
                                 'RUNNER_VERSION_POLICY_PASSED': runner_marker,
                                 'VISUAL_POLICY_PASSED': visual_marker})
                        self.assertEqual(result.returncode == 0, success)

if __name__ == '__main__':
    unittest.main()
