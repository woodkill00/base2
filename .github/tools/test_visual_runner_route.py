from copy import deepcopy
import unittest
from visual_runner_route import classify, route
from visual_runner_coverage import coverage
from visual_workflow_contract import audit, PREFIX
from test_visual_runner_coverage import record


class RouteTests(unittest.TestCase):
    def setUp(self):
        self.commit, self.tree = '1' * 40, '2' * 40
        self.plan = dict(schemaVersion=1, commit=self.commit, tree=self.tree,
                         tasks=['contact-signup', 'webkit-workspace'])
        self.aws = record('7.0.0-1018-aws', 42)['worker']
        self.azure = record('7.0.0-1020-azure', 41)['worker']

    def test_one_plan_runs_on_either_assignment(self):
        for provider, worker in (('aws', self.aws), ('azure', self.azure)):
            with self.subTest(provider=provider):
                self.assertEqual(route(worker, self.plan, self.commit, self.tree),
                                 {'status': 'ready', 'provider': provider,
                                  'tasks': ['contact-signup', 'webkit-workspace']})

    def test_unknown_image_and_suffixed_kernel_fail_closed(self):
        for worker in (dict(self.aws,image='new'), dict(self.aws,kernel='unreviewed-aws')):
            self.assertIsNone(classify(worker))
            self.assertEqual(route(worker,self.plan,self.commit,self.tree)['status'],'blocked')

    def test_wrong_candidate_rejected(self):
        self.assertEqual(route(self.aws,self.plan,self.commit,'3'*40)['reason'],
                         'wrong-or-incomplete-candidate-plan')

    def test_empty_duplicate_and_invalid_tasks_rejected(self):
        for tasks in ([], ['work', 'work'], ['../work'], {'aws': ['work']}, [None]):
            candidate = dict(self.plan, tasks=tasks)
            for worker in (self.aws, self.azure):
                self.assertEqual(route(worker, candidate, self.commit, self.tree)['reason'],
                                 'invalid-focused-task-list')

    def test_provider_specific_plan_cannot_make_the_other_assignment_idle(self):
        candidate = dict(self.plan, pending={'aws': ['work'], 'azure': []})
        self.assertEqual(route(self.azure, candidate, self.commit, self.tree)['status'], 'blocked')

    def test_azure_receipt_relabelled_as_aws_is_not_proof(self):
        azure = record('7.0.0-1020-azure',41)
        for cast in (lambda x:x, str):
            aws=deepcopy(azure)
            aws['worker']['kernel']='7.0.0-1018-aws'
            aws['authorization']['evidenceJobId']=cast(aws['authorization']['evidenceJobId'])
            self.assertEqual(coverage({'schemaVersion':1,'profiles':[azure,aws]}),'runner-evidence-reused')


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.checkout={'uses':'actions/checkout@'+'0'*40}
        self.preflight={'id':'visual-runner-preflight','run':'python3 .github/tools/visual_runner_route.py --release'}
        self.native={'run':'npm run test:media-release'}

    def check(self, steps, **kw):
        return audit('example.yml', {'jobs':{'visual':dict({'runs-on':'ubuntu-24.04','steps':steps},**kw)}})

    def test_normal_and_guarded_visual_workflows(self):
        self.assertFalse(self.check([self.checkout,self.preflight,self.native]))
        self.assertFalse(self.check([self.checkout,self.preflight,dict(self.native,**{'if':PREFIX+'always() && !cancelled())'})]))

    def test_missing_late_or_conditional_preflight_rejected(self):
        for steps in ([self.checkout,self.native], [self.checkout,self.native,self.preflight],
                      [self.checkout,dict(self.preflight,**{'if':'false'}),self.native],
                      [self.checkout,dict(self.preflight,**{'continue-on-error':True}),self.native]):
            self.assertTrue(self.check(steps))

    def test_unknown_runner_and_work_around_preflight_rejected(self):
        self.assertTrue(self.check([self.checkout,self.preflight,self.native],**{'runs-on':'ubuntu-latest'}))
        for cond in ('always()', 'failure()', PREFIX + 'always()) || (true)'):
            self.assertTrue(self.check([self.checkout,self.preflight,dict(self.native,**{'if':cond})]))
        self.assertTrue(self.check([self.checkout,{'run':'npm ci'},self.preflight,self.native]))

    def test_non_visual_work_is_not_coupled(self):
        self.assertFalse(audit('ordinary.yml',{'jobs':{'unit':{'runs-on':'ubuntu-latest','steps':[{'run':'npm test'}]}}}))

    def test_workflow_cannot_supply_own_provider_or_shell(self):
        self.assertTrue(self.check([self.checkout,self.preflight,self.native],env={'ImageVersion':'fake'}))
        self.assertTrue(self.check([self.checkout,dict(self.preflight,shell='custom {0}'),self.native]))

    def test_declared_required_entrypoints_cannot_be_deleted(self):
        self.assertIn('complete-gate: declared visual job missing',
                      audit('ci-complete-gate.yml', {'jobs':{}}))
