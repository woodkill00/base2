"""Disposable Base2 owner and OpenClaw evidence integration."""
from contextlib import closing
from copy import deepcopy
import os
import socket
import sqlite3
import unittest
from unittest.mock import Mock, patch

import pi_preview_integrated as integrated
import preview_health as health
from preview_health_inventory import Inventory, OwnerGuard, install_inventory
from preview_health_local_source import acquire, receive
from project_preview_contract import canonical
from preview_health_shared import SharedEvidence, StorageFailure, install_schema
from scripts.python.pi_preview_shared import (
    DeploymentProjection, OwnerCallbacks, SharedRegistration, ScopeHead, install_scope, connect_existing,
)
from scripts.python.pi_preview_registration import digest, Rejected


class SharedOwner(unittest.TestCase):
    def setUp(self, configure=None):
        fixture = self.fixture = integrated.Integrated()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        case = self.case = fixture.case
        fixture.archive = getattr(self, 'owner_path', fixture.archive.with_name('scope.db'))
        with closing(sqlite3.connect(fixture.archive)) as db:
            install_scope(db, case.genesis, install_schema, install_inventory)
        self.connect = lambda: connect_existing(fixture.archive)
        writer = self.connect()
        self.addCleanup(writer.close)
        head = ScopeHead(writer, case.policy, case.anchor)
        case.store = SharedRegistration(writer, case.policy, case.genesis, head, case.trust,
                                        case.store.review, case.inputs, environment=case, audit=case.audit)
        if configure:
            configure(fixture)
        broker = fixture.broker()
        self.broker = broker
        self.roles = deepcopy(broker.registered)
        self.scope = dict(project_id='demo-site', profile_id='development', preview_id='preview-one')
        self.actor = 'collector-one'
        self.binding = dict(self.scope, revision=case.plan['manifest']['revision'],
                            artifact_digest=digest(case.plan['manifest']), policy_revision=case.policy['policy_digest'])
        packet = fixture.packet
        packet['serversTransports'] = {}
        self.stamp = dict(epoch=packet['stream']['epoch'], cursor=10, retention_floor=1,
                          generation=deepcopy(packet['generation']), versions=broker.policy['versions'],
                          coverage={k:True for k in broker.policy['versions']}, expires_at=106)
        self.generation = digest(self.stamp['generation'])
        self.terminal = True

        def provider(*keys):
            return lambda: dict(terminal=self.terminal, witness=digest(self.stamp),
                                data={key:packet[key] for key in keys})

        self.reader = Inventory(provider('routers','services','middlewares','serversTransports'),
                                provider('inventory'),provider('instances'),provider('images'),None)
        self.clock = Mock(return_value=100)
        self.audit = Mock(return_value=None)
        self.approved = deepcopy(self.stamp)
        self.guard = self.new_guard()
        self.guard.recover()
        self.callbacks = OwnerCallbacks(case.store, case.collector, self.scope, self.actor,
                                        self.project, self.guard.grants)
        if configure:
            return
        self.service = self.open_service()
        self.service.recover()
        self.capture(100)

    def new_guard(self):
        def reconcile(db, stamp, serial):
            if stamp != self.approved or not db.in_transaction or serial <= 0:
                raise Rejected('BASELINE_DENIED')

        def measure():
            return health.collect(self.binding, self.actor, 1, self.clock(), lambda role: dict(
                ready=True, revision=self.binding['revision'], artifact_digest=self.binding['artifact_digest']))

        def change(kind):
            self.stamp['cursor'] += 1
            self.stamp['generation'][kind] = digest([kind,self.stamp['cursor']])

        return OwnerGuard(connect=self.connect, reader=self.reader, witness=lambda:self.stamp,
                          reconcile=reconcile, clock=self.clock, admission=self.broker.store,
                          peer=self.broker.peer, measure=measure, producer=self.actor,
                          mutators={'routing':lambda:change('routing'), 'instances':lambda:change('deployment')})

    def capture(self, start):
        broker = self.broker
        request = broker.store.issue(broker.peer,start)
        self.clock.return_value = start+1

        raw = self.collect(request)
        self.receipt = broker.store.accept(broker.peer,request,raw,start+1,reconciliation='fixture')
        self.head = self.receipt['registration_head']
        self.clock.return_value = start+2
        self.sample = self.guard.observe(self.receipt)

    def collect(self, request):
        broker = self.broker
        def verify_request(candidate):
            if candidate != request or candidate['registration_head'] != broker.reader()['head_digest']:
                raise Rejected('REQUEST_CHANGED')

        peer = os.getuid(), os.getpid()
        sender, receiver = socket.socketpair(socket.AF_UNIX,socket.SOCK_SEQPACKET)
        with sender, receiver:
            sender.sendall(canonical(request))
            acquire(receiver,peer,policy=broker.policy,registered=self.roles,
                    role_policies=self.fixture.native_policy,reader=self.reader,
                    barrier=self.guard.barrier,profile=self.reader.profile,
                    clock=self.clock,verify_request=verify_request)
            return receive(sender,*peer)

    def project(self, db, plan):
        self.assertTrue(db.in_transaction)
        self.assertIsNot(db, self.case.store.db)
        if plan['environment']['configuration_digest'] != digest(self.roles):
            raise Rejected('ENVIRONMENT_CHANGED')
        return self.roles, self.generation

    def open_service(self):
        return SharedEvidence(connect=self.connect, current=self.callbacks.current,
                              verify_pair=self.callbacks.verify_pair, clock=self.clock, audit=self.audit,
                              inventory_check=self.guard.inventory_check)

    def publish(self):
        return self.service.publish(self.receipt, self.sample)

    def consume(self):
        return self.service.consume(self.head, self.sample['evidence_digest'])

    def revoke(self):
        state = self.case.store._chain(self.head)[0]['state']
        return self.case.revoke(state)

    def test_publish_consume_and_replay(self):
        self.publish()
        self.assertFalse(self.consume()['execution_authorized'])
        with self.assertRaisesRegex(ValueError,'SHARED_SUPERSEDED'):
            self.consume()
        with self.assertRaisesRegex(ValueError,'SHARED_REPLAY'):
            self.publish()

    def test_replacement(self):
        self.fixture.replace_registration()
        with self.assertRaisesRegex(ValueError,'SHARED_HEAD_CHANGED'):
            self.publish()

    def test_revocation_and_recovery(self):
        self.publish()
        state = self.revoke()
        with self.assertRaisesRegex(ValueError,'SHARED_REVOKED'):
            self.consume()
        self.case.store.write(self.case.recovery, self.case.recovery_plan(state))
        with self.assertRaisesRegex(ValueError,'SHARED_HEAD_CHANGED'):
            self.publish()

    def test_publication_holds_writer_lock(self):
        writer = self.case.store.db
        writer.execute('PRAGMA busy_timeout=0')
        def contested(db, plan):
            with self.assertRaisesRegex(sqlite3.OperationalError,'locked'):
                self.fixture.replace_registration()
            return self.project(db, plan)
        with patch.object(self.callbacks,'project',side_effect=contested):
            self.publish()
        self.fixture.replace_registration()
        with self.assertRaisesRegex(ValueError,'SHARED_HEAD_CHANGED'):
            self.consume()

    def test_pair_and_environment(self):
        self.receipt['checkpoint_digest'] = digest('other')
        with self.assertRaisesRegex(ValueError,'SHARED_PAIR_INVALID'):
            self.publish()
        self.case.binding.invalid.add(self.case.plan['environment']['verification_receipt_digest'])
        with self.assertRaisesRegex(ValueError,'SHARED_HEAD_UNAVAILABLE'):
            self.publish()

    def test_protected_deployment_drift(self):
        plan = self.case.plan
        binding = dict(plan['environment'])
        ref = binding.pop('verification_receipt_digest')
        binding.update(epoch=plan['epoch'], policy_digest=plan['policy_digest'])
        expected = dict(binding=binding, roles=self.roles, generation=self.generation)
        observed = deepcopy(expected)
        self.callbacks.project = DeploymentProjection(
            lambda db,key:{ref:expected}[key],
            lambda db,scope:{plan['scope_digest']:observed}[scope])
        self.publish()
        observed['roles']['api']['mount_digest'] = digest('changed')
        with self.assertRaisesRegex(ValueError,'SHARED_HEAD_UNAVAILABLE'):
            self.consume()

    def test_expiry(self):
        self.publish()
        self.clock.return_value = 106
        with self.assertRaisesRegex(ValueError,'SHARED_INVENTORY_CHANGED'):
            self.consume()

    def test_restart(self):
        self.publish()
        self.service = self.open_service()
        with self.assertRaisesRegex(ValueError,'SHARED_RECOVERY_REQUIRED'):
            self.consume()
        self.service.recover()
        with self.assertRaisesRegex(ValueError,'SHARED_SUPERSEDED'):
            self.consume()

    def test_audit_failure(self):
        self.publish()
        self.audit.side_effect = OSError()
        with self.assertRaisesRegex(ValueError,'SHARED_REPLAY') as failure:
            self.publish()
        self.assertIn('AUTHORITY_AUDIT_UNAVAILABLE',failure.exception.__notes__)
        with self.assertRaisesRegex(ValueError,'SHARED_SUPERSEDED'):
            self.consume()

    def test_failed_commit_and_lost_ack(self):
        for committed in (False, True):
            db = self.connect()
            proxy = Mock(wraps=db)
            def fail():
                if committed:
                    db.commit()
                raise sqlite3.OperationalError('synthetic')
            proxy.commit.side_effect = fail
            with patch.object(self.service,'connect',return_value=proxy), self.assertRaises(StorageFailure):
                self.publish()
            self.assertTrue(self.service.blocked)
            self.service.recover()
        with self.assertRaisesRegex(ValueError,'SHARED_REPLAY'):
            self.publish()

    def test_owner_witness_outage(self):
        with patch.object(self.case.anchor,'compare_and_swap',side_effect=OSError()), self.assertRaises(OSError):
            self.fixture.replace_registration()
        with self.assertRaisesRegex(ValueError,'SHARED_HEAD_UNAVAILABLE'):
            self.publish()
        self.assertIn(('write','REGISTRATION_WRITE_FAILED'), self.case.failures)

    def test_changed_generation_and_superseded_admission(self):
        original = self.generation
        self.generation = digest('changed')
        with self.assertRaisesRegex(ValueError,'SHARED_PAIR_INVALID'):
            self.publish()
        self.generation = original
        with patch.object(self.callbacks,'grants',side_effect=Rejected('ADMISSION_SUPERSEDED')):
            with self.assertRaisesRegex(ValueError,'SHARED_PAIR_INVALID'):
                self.publish()
        self.clock.return_value = 106
        with self.assertRaisesRegex(ValueError,'SHARED_PAIR_INVALID'):
            self.publish()

    def test_reload_and_reacquire(self):
        self.guard.mutate('routing')
        with self.assertRaisesRegex(ValueError,'SHARED_PAIR_INVALID'):
            self.publish()
        with self.assertRaisesRegex(ValueError,'BASELINE_DENIED'):
            self.guard.recover()
        self.stamp['expires_at'] = 116
        self.approved = deepcopy(self.stamp)
        self.generation = digest(self.approved['generation'])
        self.guard.recover()
        with self.assertRaisesRegex(ValueError,'SHARED_PAIR_INVALID'):
            self.publish()
        self.capture(110)
        self.publish()
        self.assertFalse(self.consume()['execution_authorized'])

    def test_instance_change_before_consumption(self):
        self.publish()
        self.guard.mutate('instances')
        with self.assertRaisesRegex(ValueError,'SHARED_SUPERSEDED'):
            self.consume()

    def test_retention_and_restart(self):
        self.publish()
        self.stamp['retention_floor'] = 12
        with self.assertRaisesRegex(ValueError,'SHARED_INVENTORY_CHANGED'):
            self.consume()
        restarted = self.new_guard()
        self.assertTrue(restarted.blocked)
        with self.assertRaisesRegex(ValueError,'SOURCE_RETENTION_LOSS'):
            restarted.recover()

    def test_incomplete_page(self):
        self.terminal = False
        with self.assertRaisesRegex(ValueError,'SOURCE_INCOMPLETE'):
            self.capture(103)

    def test_owner_lock_blocks_publication(self):
        original = self.case.store._persist
        def contend(head, key, blob):
            original(head, key, blob)
            connection = self.connect()
            connection.execute('PRAGMA busy_timeout=0')
            with patch.object(self.service,'connect',return_value=connection):
                with self.assertRaises(StorageFailure):
                    self.publish()
        with patch.object(self.case.store,'_persist',side_effect=contend):
            self.fixture.replace_registration()
        self.assertTrue(self.service.blocked)
        self.service.recover()
        with self.assertRaisesRegex(ValueError,'SHARED_HEAD_CHANGED'):
            self.publish()

    def test_owner_rollback_and_denied_audit(self):
        with patch.object(self.case.store,'_insert',side_effect=sqlite3.OperationalError()):
            with self.assertRaises(sqlite3.OperationalError):
                self.fixture.replace_registration()
        self.assertEqual(self.case.store.load_versioned(self.case.collector)[0],self.head)
        with patch.object(self.case.audit,'append',side_effect=OSError()):
            with self.assertRaises(PermissionError) as error:
                self.case.store.write(self.case.collector,self.case.plan)
        self.assertIn('REGISTRATION_FAILURE_AUDIT_UNAVAILABLE',error.exception.__notes__)
