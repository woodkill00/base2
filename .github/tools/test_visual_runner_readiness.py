import copy
import unittest
from test_visual_runner_coverage import record
from visual_runner_readiness import plan

class ReadinessTests(unittest.TestCase):
    def setUp(self):
        self.aws=record('7.0.0-1018-aws',42)
        self.azure=record('7.0.0-1020-azure',41)

    def check(self, rows, fingerprints=None):
        return plan({'schemaVersion':1,'profiles':rows}, 'new',
                    fingerprints or (lambda ref:'new'), lambda ref,tree:True)

    def test_both_current_may_proceed_to_protected_seal(self):
        result=self.check([self.aws,self.azure])
        self.assertTrue(result['readyForProtectedVerification'])
        self.assertEqual(set(result['providers']),{'aws','azure'})
        self.assertTrue(all(r['status']=='current-source-signature-still-required' for r in result['providers'].values()))

    def test_one_missing_one_stale_no_need_to_dispatch_blind(self):
        for kept,missing,entry in [('aws','azure',self.aws),('azure','aws',self.azure)]:
            result=self.check([entry],lambda ref:'old')
            self.assertFalse(result['readyForProtectedVerification'])
            self.assertEqual(result['providers'][kept]['status'],'review-visual-inputs-changed')
            self.assertEqual(result['providers'][missing]['status'],'missing-qualified-profile')

    def test_source_change_requires_both(self):
        result=self.check([self.aws,self.azure],lambda ref:'old')
        self.assertFalse(result['readyForProtectedVerification'])
        self.assertEqual([v['status'] for v in result['providers'].values()],
                         ['review-visual-inputs-changed']*2)

    def test_copied_receipt_remains_ineligible(self):
        duplicate=copy.deepcopy(self.aws)
        duplicate['worker']['kernel']='7.0.0-1020-azure'
        result=self.check([self.aws,duplicate])
        self.assertFalse(result['readyForProtectedVerification'])
        self.assertEqual(result['catalogIssue'],'runner-evidence-reused')
