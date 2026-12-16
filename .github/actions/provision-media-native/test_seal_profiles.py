import runpy
import unittest

seal = runpy.run_path('seal-review.py')
selector = runpy.run_path('select-runner.py')
build = seal['build_receipt']
Rejected = seal['ReviewRejected']


def fixture():
    azure=dict(os='ubuntu',osVersion='24.04',architecture='x86_64',
               image='20261129.29.1',kernel='7.0.0-1020-azure')
    aws=dict(azure,kernel='7.0.0-1018-aws')
    a=dict(approvalRunId=1,approvalWorkflowId=2,approvalHeadSha='a'*40,
           candidateCommit='b'*40,candidateTree='c'*40,evidenceRunId=3,
           evidenceAttempt=1,evidenceJobId=10,evidenceHeadSha='f'*40,bundleSha256='d'*64)
    b=dict(a,approvalRunId=4,approvalHeadSha='e'*40,evidenceRunId=5,evidenceJobId=11,bundleSha256='e'*64)
    return azure,aws,dict(schemaVersion=1,profiles=[dict(worker=azure,authorization=a),dict(worker=aws,authorization=b)])


class SealProfiles(unittest.TestCase):
    def test_active_is_exact_but_all_profiles_verified(self):
        azure,aws,cat=fixture()
        def verify(w,a):
            return {'authorization': a, 'bundleText': w['kernel']}
        lhs=build(cat,azure,selector,verify)
        rhs=build(cat,aws,selector,verify)
        self.assertEqual(lhs['reviews'],rhs['reviews'])
        for receipt,worker in ((lhs,azure),(rhs,aws)):
            self.assertEqual(receipt['schemaVersion'],2)
            active=next(r for r in receipt['reviews'] if r['profile']==receipt['activeProfile'])
            self.assertEqual(active['seal']['bundleText'],worker['kernel'])
        self.assertNotEqual(lhs['activeProfile'],rhs['activeProfile'])

    def test_unknown_or_conflicting_catalog_fails_before_fetch(self):
        azure,aws,cat=fixture()
        def never(*_):
            self.fail('unexpected approval fetch')
        with self.assertRaisesRegex(Rejected,'runner-fingerprint-not-reviewed'):
            build(cat,dict(aws, kernel='unqualified'),selector,never)
        cat['profiles'][1]['authorization']['candidateTree']='f'*40
        with self.assertRaisesRegex(Rejected,'source-mismatch'):
            build(cat,azure,selector,never)
        _,_,cat=fixture()
        cat['profiles'][1]['authorization']['evidenceRunId']=3
        with self.assertRaisesRegex(Rejected,'reuses-evidenceRunId'):
            build(cat,azure,selector,never)

    def test_bad_inactive_approval_blocks_active_worker(self):
        azure,aws,cat=fixture()
        def verify(w,a):
            if w==azure:
                raise Rejected('owner-approval-missing')
        with self.assertRaisesRegex(Rejected,r'runner-[a-f0-9]+: owner-approval-missing'):
            build(cat,aws,selector,verify)

    def test_legacy_single_receipt(self):
        azure,_,cat=fixture()
        cat['profiles'].pop()
        marker=dict(authorization={},bundleText='fixture')
        self.assertEqual(build(cat,azure,selector,lambda *_:marker),marker)


if __name__=='__main__':
    unittest.main()
