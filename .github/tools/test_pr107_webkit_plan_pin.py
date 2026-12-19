"""The hosted route must see the same pins as checkout and evidence."""
import contextlib
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
PLAN = ROOT / '.github/adjacent-review/pr107-workspace-webkit-plan.json'
WORKFLOW = ROOT / '.github/workflows/pr107-workspace-webkit-receipt-once.yml'
SPEC = importlib.util.spec_from_file_location('router', Path(__file__).with_name('visual_runner_route.py'))
ROUTER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ROUTER)

class WebKitPlanPin(unittest.TestCase):
    def test_workflow_and_plan_agree(self):
        text = WORKFLOW.read_text()
        plan = ROUTER.read_plan(PLAN)
        self.assertIn('BASE2_EVIDENCE_SOURCE: '+plan['commit'], text)
        self.assertIn('BASE2_EVIDENCE_TREE: '+plan['tree'], text)
        self.assertIn('ref: '+plan['commit'], text)
        self.assertIn(hashlib.sha256(PLAN.read_bytes()).hexdigest()+' "$d/plan.json"', text)
        self.assertEqual(plan['tasks'], ['webkit-workspace'])

    def invoke(self,kernel,stale=False):
        plan = ROUTER.read_plan(PLAN)
        commit = '0'*40 if stale else plan['commit']
        captured = io.StringIO()
        with (patch.dict(os.environ, {'RUNNER_ENVIRONMENT':'github-hosted',
              'ImageOS':'ubuntu24','ImageVersion':'20261129.29.1'}),
              patch.object(sys,'argv',['visual_runner_route.py','--focused-plan',str(PLAN)]),
              patch.object(ROUTER.platform,'freedesktop_os_release',return_value={'ID':'ubuntu','VERSION_ID':'24.04'}),
              patch.object(ROUTER.platform,'machine',return_value='x86_64'),
              patch.object(ROUTER.platform,'release',return_value=kernel),
              patch.object(ROUTER.subprocess,'check_output',return_value=commit+'\n'+plan['tree']+'\n'),
              contextlib.redirect_stdout(captured)):
            if stale or kernel=='unknown':
                with self.assertRaises(SystemExit) as caught:
                    ROUTER.main()
                self.assertEqual(caught.exception.code,2)
            else:
                ROUTER.main()
        return json.loads(captured.getvalue())

    def test_actual_entrypoint_accepts_either_eligible_runner(self):
        for provider,kernel in [('aws','7.0.0-1018-aws'),('azure','7.0.0-1020-azure')]:
            with self.subTest(provider=provider):
                self.assertEqual(self.invoke(kernel),dict(stage='visual-runner-preflight',status='ready',
                    provider=provider,tasks=['webkit-workspace']))

    def test_actual_entrypoint_rejects_stale_pin_and_unknown_runner(self):
        self.assertEqual(self.invoke('7.0.0-1018-aws',True)['reason'],'wrong-or-incomplete-candidate-plan')
        self.assertEqual(self.invoke('unknown')['reason'],'unqualified-runner-profile')
