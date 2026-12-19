"""Synthetic policy and normalized inspector fixtures; no daemon or credentials."""
from copy import deepcopy
import hashlib
import json
import unittest

from scripts.python.pi_preview_inspection import inspection_deadline, promote, role_registrations
from scripts.tests.test_pi_preview_release import image, package


class InspectionTests(unittest.TestCase):
    def setUp(self):
        self.roles = ('frontend','api')
        self.images = {r: package(image(n)) for r,n in zip(self.roles, '12')}
        self.policies = {r: dict(builder='sample-builder',inputs_digest=n*64) for r,n in zip(self.roles,'34')}
        self.blobs = {r:r.encode() for r in self.roles}
        self.claims = {r: dict(self.policies[r],role=r,revision='a'*40,platform='linux/amd64',
                               manifest_digest=self.images[r][0]['digest'][7:]) for r in self.roles}
        # Public inspector_fixture and producer_fixture at OpenClaw 83c8fbc7.
        roles = {}
        observed = {}
        for role, art, ident in [('frontend','d','f'),('api','e','1')]:
            route = hashlib.sha256(('{"role":"'+role+'"}').encode()).hexdigest()
            approved = dict(route_digest=route,network_digest='2'*64,port=8080,
                            artifact_digest=art*64,config_digest='3'*64,platform='linux-amd64',
                            launch_digest='4'*64,mount_digest='5'*64)
            roles[role] = approved
            backend = dict(instance_digest=ident*64,network_digest='2'*64,port=8080)
            instance = {k:v for k,v in approved.items() if k not in ('route_digest','network_digest','port')}
            observed[role] = dict(route_digest=route,complete=True,simple_service=True,
                                  backends=[backend],instances=[dict(instance,instance_digest=ident*64,running=True)])
        gen = dict(boot='6'*64,daemon='7'*64,deployment='8'*64,policy='c'*64,trust='9'*64,routing='0'*64)
        self.reg = dict(roles=roles,lease_end=1600,policy_revision=gen['policy'],
                        generation_digest=hashlib.sha256(json.dumps(gen,sort_keys=True,separators=(',',':')).encode()).hexdigest())
        self.snap = dict(schema_version=1,generation=gen,stream=dict(epoch='a'*64,cursor=10,complete=True),roles=observed)

    def deadline(self, first, second, now=1001):
        return inspection_deadline(self.reg,first,second,started_at=1000,now=now,membership_expires_at=1200)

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

    def test_registrations_bind_both_config_and_manifest(self):
        routes = {role: {k:v for k,v in spec.items() if k in
                         ('route_digest','network_digest','port','launch_digest','mount_digest')}
                  for role,spec in self.reg['roles'].items()}
        manifest, regs = role_registrations('a'*40,'linux/amd64',self.policies,self.images,
                                            self.blobs,lambda role, _: self.claims[role],routes)
        for role,digit in zip(self.roles,'12'):
            self.assertEqual(regs[role],dict(routes[role],artifact_digest=manifest['components'][role],
                                             config_digest=digit*64,platform='linux-amd64'))

    def test_boundaries(self):
        self.assertEqual(self.deadline(self.snap,self.snap),1200)
        for now in (999,1200,1600):
            with self.assertRaises(ValueError):
                self.deadline(self.snap,self.snap,now)

    def test_incomplete_or_ambiguous_even_if_samples_agree(self):
        mutations = [('simple_service',False),('complete',1),('instances',[])]
        for key,value in mutations:
            snap=deepcopy(self.snap);snap['roles']['api'][key]=value
            with self.assertRaises(ValueError):
                self.deadline(snap,snap)
        for key in ('backends','instances'):
            snap=deepcopy(self.snap);snap['roles']['frontend'][key]*=2
            with self.assertRaises(ValueError):
                self.deadline(snap,snap)
        for group,keys in [('instances',['config_digest','platform','launch_digest','mount_digest','artifact_digest','running']),
                           ('backends',['instance_digest','network_digest','port'])]:
            for key in keys:
                snap=deepcopy(self.snap);snap['roles']['api'][group][0][key]='unexpected'
                with self.subTest(key=key),self.assertRaises(ValueError):
                    self.deadline(snap,snap)
        snap=deepcopy(self.snap);del snap['roles']['api']
        with self.assertRaises(ValueError):
            self.deadline(snap,snap)

    def test_event_continuity_and_policy(self):
        for key,value in [('epoch','f'*64),('cursor',11),('complete',False)]:
            after=deepcopy(self.snap);after['stream'][key]=value
            with self.assertRaises(ValueError):
                self.deadline(self.snap,after)
        for key in self.snap['generation']:
            after=deepcopy(self.snap);after['generation'][key]='b'*64
            with self.subTest(key=key),self.assertRaises(ValueError):
                self.deadline(after,after)
        after=deepcopy(self.snap)
        for group in ('instances','backends'):
            after['roles']['api'][group][0]['instance_digest']='a'*64
        with self.assertRaises(ValueError):
            self.deadline(self.snap,after)
