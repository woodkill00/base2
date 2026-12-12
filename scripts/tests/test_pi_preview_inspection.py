"""Synthetic policy and normalized inspector fixtures; no daemon or credentials."""
from copy import deepcopy
import unittest

from scripts.python.pi_preview_inspection import inspection_deadline, promote
from scripts.tests.test_pi_preview_release import image, package


class InspectionTests(unittest.TestCase):
    def setUp(self):
        self.roles = ('frontend','api')
        self.images = {r: package(image(n)) for r,n in zip(self.roles, '12')}
        self.policies = {r: dict(builder='sample-builder',inputs_digest=n*64) for r,n in zip(self.roles,'34')}
        self.blobs = {r:r.encode() for r in self.roles}
        self.claims = {r: dict(self.policies[r],role=r,revision='a'*40,platform='linux/amd64',
                               manifest_digest=self.images[r][0]['digest'][7:]) for r in self.roles}
        roles = {r:dict(route=n*64,network='3'*64,launch='4'*64,manifest_digest=self.claims[r]['manifest_digest'])
                 for r,n in zip(self.roles,'56')}
        self.reg = dict(generation='a'*64,lease_end=1220,roles=roles)
        self.snap = dict(generation=self.reg['generation'],epoch=7,observed_at=1000,roles={})
        for r,a in roles.items():
            member=dict(instance_digest=a['route'],manifest_digest=a['manifest_digest'],launch=a['launch'])
            self.snap['roles'][r]=dict(winning_routes=[a['route']],kind='direct',
                                       backends=[dict(instances=[member],networks=[a['network']])])

    def promotion(self, verify):
        return promote('a'*40,'linux/amd64',self.policies,self.images,self.blobs,verify)

    def test_joint_promotion(self):
        def synthetic(role, raw):
            self.assertEqual(raw, self.blobs[role])
            return self.claims[role]
        manifest = self.promotion(synthetic)
        self.assertEqual(manifest['components'],{r:self.claims[r]['manifest_digest'] for r in self.roles})

    def test_mismatched_verified_claims_and_verifier_denial(self):
        for field in self.claims['api']:
            with self.subTest(field=field),self.assertRaises(ValueError):
                self.promotion(lambda role, raw: self.claims[role] | {field:'wrong'})
        def denied(role, raw):
            raise PermissionError
        with self.assertRaises(PermissionError):
            self.promotion(denied)

    def test_boundaries(self):
        self.assertEqual(inspection_deadline(self.reg,self.snap,self.snap,now=1200),1220)
        for now in (999,1220,1301):
            with self.assertRaises(ValueError):
                inspection_deadline(self.reg,self.snap,self.snap,now=now)

    def test_ambiguous_or_incomplete_even_if_both_samples_agree(self):
        for case in ('replicas','routers','weighted','mirror','unresolved','networks','override','wrong-image','denied'):
            snap=deepcopy(self.snap); obs=snap['roles']['api']; backend=obs['backends'][0]
            if case=='replicas': backend['instances'] *= 2
            elif case=='routers': obs['winning_routes'] *= 2
            elif case in ('weighted','mirror'): obs['kind']=case
            elif case=='unresolved': backend['instances']=[]
            elif case=='networks': backend['networks'].append('f'*64)
            elif case=='override': backend['instances'][0]['launch']='0'*64
            elif case=='wrong-image': backend['instances'][0]['manifest_digest']='0'*64
            else: del snap['roles']['api']
            with self.subTest(case=case),self.assertRaises(ValueError):
                inspection_deadline(self.reg,snap,snap,now=1001)

    def test_generation_epoch_or_instance_changed(self):
        for change in ('generation','epoch','instance'):
            after=deepcopy(self.snap)
            if change=='generation': after['generation']='b'*64
            elif change=='epoch': after['epoch']+=1
            else: after['roles']['api']['backends'][0]['instances'][0]['instance_digest']='c'*64
            with self.subTest(change=change),self.assertRaises(ValueError):
                inspection_deadline(self.reg,self.snap,after,now=1001)
