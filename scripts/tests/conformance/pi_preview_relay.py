"""Full-preview synthetic host to Base2 owner through a disposable TLS relay."""
from contextlib import closing
from copy import deepcopy
from pathlib import Path
import sqlite3
from string import Template
import unittest

import yaml
import pi_preview_shared as shared
import test_preview_health_host as host
import test_preview_health_relay as relay
from preview_health_relay import SourceFence, OfflineRelay, install_holds
from preview_health_host import HostProviders, ROUTES
from scripts.python.pi_preview_registration import digest, Rejected
from scripts.python.pi_preview_shared import DeploymentProjection
from scripts.python.pi_preview_build_statement import builder_commitment, verify_registered_builds


class HostFixture:
    setUpClass = classmethod(relay.RelayTests.setUpClass.__func__)

    def configure(self, fixture):
        fixture.sign_builds()
        h = self.host = host.HostTests()
        h.setUp()
        template = Template(Path('traefik/dynamic-full-preview.yml').read_text())
        rendered = template.safe_substitute(
            WEBSITE_DOMAIN='preview.example.com', FASTAPI_PORT='8080', DJANGO_PORT='8000',
            TRAEFIK_DASH_BASIC_USERS='synthetic-placeholder', OWNER_ALLOWLIST_CSV='192.0.2.0/24',
            TRAEFIK_CERT_RESOLVER='fixture', GOOGLE_CSP_STYLE_SOURCE='',
            GOOGLE_PUBLIC_REFERRER_POLICY='strict-origin-when-cross-origin')
        self.assertEqual(yaml.safe_load(rendered), h.cfg)
        self.assertEqual(set(h.http['routers']), ROUTES)
        approved = deepcopy(h.http['middlewares'])

        def resolve(name, config):
            if approved[name] != config:
                raise Rejected('AUTH_CHANGED')
            return digest(['approved',name])

        images = fixture.packet['images']
        h.rows['images'] = list(images)
        for row in h.rows['instances']:
            instance = fixture.packet['instances'][row['Id']]
            row.update(Manifest=instance['manifest_digest'], Image=instance['config_digest'])
        h.expected.update({key:digest(rows) for key,rows in h.rows.items()})
        self.providers = HostProviders(h.read,lambda key,kind:images[key][kind],h.expected,resolve,
            lambda key:fixture.packet['instances'][key]['environment_binding_digest'],
            {key:h.policies['api']['platform'] for key in images})
        cfg = self.providers.routing()['data']
        self.assertEqual(set(cfg['routers']), ROUTES - {'http-catchall'})
        for role, policy in fixture.native_policy.items():
            result = host.native.N.select_route(cfg['routers'],cfg['services'],cfg['middlewares'],
                                                policy['request'])
            self.assertEqual(result['alias'], 'react-app' if role=='frontend' else 'api')
            fixture.routes[role]['route_digest'] = result['route_digest']
        fixture.packet.update({k:cfg[k] for k in ('routers','services','middlewares')})
        fixture.packet['inventory']['endpoints'][0]['aliases'] = ['react-app']

    def prepare_owner(self):
        owner = self.owner = shared.SharedOwner()
        self.addCleanup(owner.doCleanups)
        if hasattr(self, "owner_path"):
            owner.owner_path = self.owner_path
        owner.setUp(self.configure)
        providers = self.providers
        owner.reader.sources = (providers.routing, providers.network, providers.instances, providers.images)
        plan = owner.case.plan
        binding = dict(plan['environment'])
        reference = binding.pop('verification_receipt_digest')
        binding.update(epoch=plan['epoch'],policy_digest=plan['policy_digest'])
        approved = dict(binding=binding,roles=deepcopy(owner.roles),generation=owner.generation)
        self.projections = {reference:approved}
        self.observed = deepcopy(approved)
        projection = DeploymentProjection(
            lambda db,key:self.projections[key],
            lambda db,scope:{plan['scope_digest']:self.observed}[scope])
        fixture = owner.fixture
        # Synthetic enrollment is frozen before the first read.
        self.build_checks = dict(
            approved={r:builder_commitment(policy) for r,policy in fixture.policies.items()},
            inputs=deepcopy(owner.case.inputs),
            configs={r:fixture.packet['images'][artifact]['config']
                     for r,artifact in plan['manifest']['components'].items()})
        def verified_projection(db, plan):
            fixture = owner.fixture
            verify_registered_builds(plan, fixture.policies, fixture.bundles,
                                     fixture.trusted_keys, fixture.check_current, **self.build_checks)
            return projection(db, plan)

        owner.callbacks.project = verified_projection


class RelayOwner(HostFixture, unittest.TestCase):
    def setUp(self):
        self.prepare_owner()
        path = self.owner.fixture.archive.with_name('source.db')
        with closing(sqlite3.connect(path, isolation_level=None)) as db:
            install_holds(db)
        self.connect = lambda:sqlite3.connect(path.as_uri()+'?mode=rw',uri=True,isolation_level=None)
        self.source = SourceFence(self.connect)
        self.acquire(100)

    def open_relay(self):
        return OfflineRelay(*self.contexts,'source.example.invalid',self.pins[1],self.pins[0],
                            self.scope,self.source,self.owner.clock,lambda session:session==self.link.session)

    def acquire(self,start):
        o = self.owner
        self.host.witness = self.host.expected['witness'] = digest(o.approved)
        b = o.broker
        o.clock.return_value = start+1
        self.request = b.store.issue(b.peer,start)
        self.scope = {k:b.policy[k] for k in ('scope_digest','policy_digest','source','audience')}
        current = b.reader()
        self.scope.update(registration_head=current['head_digest'],registration_digest=digest(current['roles']))
        self.link = self.open_relay()
        o.service = o.open_service()
        o.service.commit_fence = self.link.check_commit
        o.service.recover()
        o.receipt = self.link.exchange(self.request,o.collect,
            lambda r,raw:b.store.accept(b.peer,r,raw,start+1,reconciliation='fixture'))
        o.head = o.receipt['registration_head']
        o.clock.return_value = start+2
        o.sample = o.guard.observe(o.receipt)

    def publish(self):
        o = self.owner
        return self.link.commit('publish',o.service,o.receipt,o.sample)

    def consume(self):
        return self.link.commit('consume',self.owner.service,self.scope['registration_head'],
                                self.owner.sample['evidence_digest'])

    def test_hold_and_replay(self):
        self.publish()
        with self.assertRaisesRegex(ValueError,'REMOTE_FENCE_CHANGED'):
            self.source.mutate(self.owner.guard,'routing')
        self.assertFalse(self.consume()['execution_authorized'])
        self.link = self.open_relay()
        with self.assertRaisesRegex(ValueError,'REMOTE_REPLAY'):
            self.link.exchange(self.request,self.owner.collect,None)

    def test_missing_projection(self):
        self.owner.fixture.replace_registration()
        with self.assertRaisesRegex(ValueError,'SHARED_HEAD_UNAVAILABLE'):
            self.publish()

    def test_signed_build_substitution_before_consumption(self):
        self.publish()
        bundles = self.owner.fixture.bundles
        bundles['api'] = bundles['frontend']
        with self.assertRaisesRegex(ValueError,'SHARED_HEAD_UNAVAILABLE'):
            self.consume()

    def test_descriptor_and_signer_substitution(self):
        self.publish()
        fixture = self.owner.fixture
        key, signer = fixture.trusted_keys['frontend']
        replacement = dict(signer,issuer='unapproved')
        fixture.trusted_keys['frontend'] = key,replacement
        fixture.policies['frontend']['signer'] = replacement
        with self.assertRaisesRegex(ValueError,'SHARED_HEAD_UNAVAILABLE'):
            self.consume()

    def test_original_config_substitution(self):
        self.publish()
        self.build_checks['configs']['api'] += b' '
        with self.assertRaisesRegex(ValueError,'SHARED_HEAD_UNAVAILABLE'):
            self.consume()

    def test_builder_revoked_after_publication(self):
        self.publish()
        self.owner.fixture.check_current.side_effect = PermissionError
        with self.assertRaisesRegex(ValueError,'SHARED_HEAD_UNAVAILABLE'):
            self.consume()

    def test_environment_drift(self):
        self.publish()
        self.observed['roles']['api']['launch_digest'] = digest('changed')
        with self.assertRaisesRegex(ValueError,'SHARED_HEAD_UNAVAILABLE'):
            self.consume()

    def test_replace(self):
        new_reference = digest([self.scope['registration_head'],'environment'])
        self.projections[new_reference] = deepcopy(next(iter(self.projections.values())))
        self.owner.fixture.replace_registration()
        with self.assertRaisesRegex(ValueError,'SHARED_HEAD_CHANGED'):
            self.publish()

    def test_revoke(self):
        self.publish()
        self.owner.revoke()
        with self.assertRaisesRegex(ValueError,'SHARED_REVOKED'):
            self.consume()

    def test_expiry(self):
        self.owner.clock.return_value = 106
        with self.assertRaisesRegex(ValueError,'REMOTE_EXPIRED'):
            self.publish()

    def test_disconnect(self):
        self.publish()
        self.link.disconnect()
        with self.assertRaisesRegex(ValueError,'REMOTE_SEQUENCE'):
            self.consume()
        with self.assertRaisesRegex(ValueError,'REMOTE_FENCE_CHANGED'):
            self.source.mutate(self.owner.guard,'instances')

    def test_lost_ack_restart_and_fresh_capture(self):
        confirm = self.link._confirm
        def interrupt(action,stage,subject):
            if stage == 'committed':
                self.link.disconnect()
            confirm(action,stage,subject)
        self.link._confirm = interrupt
        with self.assertRaisesRegex(ValueError,'REMOTE_DISCONNECTED'):
            self.publish()
        o = self.owner
        with closing(o.connect()) as db:
            self.assertEqual(db.execute('SELECT code FROM preview_events ORDER BY seq DESC LIMIT 1').fetchone(),('PUBLISH',))
        self.source = SourceFence(self.connect)
        with self.assertRaisesRegex(ValueError,'REMOTE_FENCE_CHANGED'):
            self.source.mutate(o.guard,'routing')
        with self.assertRaisesRegex(ValueError,'REMOTE_RECOVERY_REQUIRED'):
            self.source.reconcile(lambda key:False)
        def invalidate(key):
            self.assertEqual(key,self.link.key)
            o.service.recover()
            o.guard.invalidate()
        self.source.reconcile(invalidate)
        o.stamp.update(epoch=digest('new epoch'),expires_at=116)
        o.approved = deepcopy(o.stamp)
        o.guard.recover()
        self.acquire(110)
        self.publish()
        self.assertFalse(self.consume()['execution_authorized'])
