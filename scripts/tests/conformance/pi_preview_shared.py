"""Disposable Base2 owner and OpenClaw evidence integration."""
from contextlib import closing
from copy import deepcopy
import sqlite3
import unittest
from unittest.mock import Mock, patch

import pi_preview_integrated as integrated
import preview_health as health
from preview_health_shared import SharedEvidence, StorageFailure, install_schema
from scripts.python.pi_preview_shared import (
    OwnerCallbacks, SharedRegistration, ScopeHead, install_scope, connect_existing,
)
from scripts.python.pi_preview_registration import digest, Rejected


class SharedOwner(unittest.TestCase):
    def setUp(self):
        fixture = self.fixture = integrated.Integrated()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        case = self.case = fixture.case
        fixture.archive = fixture.archive.with_name('scope.db')
        with closing(sqlite3.connect(fixture.archive)) as db:
            install_scope(db, case.genesis, install_schema)
        self.connect = lambda: connect_existing(fixture.archive)
        writer = self.connect()
        self.addCleanup(writer.close)
        head = ScopeHead(writer, case.policy, case.anchor)
        case.store = SharedRegistration(writer, case.policy, case.genesis, head, case.trust,
                                        case.store.review, case.inputs, environment=case, audit=case.audit)
        broker = fixture.broker()
        self.receipt = broker.bootstrap()
        broker.store.check_admission(broker.peer, self.receipt, 102)
        self.head = self.receipt['registration_head']
        self.roles = deepcopy(broker.registered)
        self.generation = digest(broker.snap['generation'])
        self.scope = dict(project_id='demo-site', profile_id='development', preview_id='preview-one')
        self.actor = 'collector-one'
        binding = dict(self.scope, revision=case.plan['manifest']['revision'],
                       artifact_digest=digest(case.plan['manifest']), policy_revision=case.policy['policy_digest'])
        self.sample = health.collect(binding, self.actor, 1, 102, lambda role: dict(
            ready=True, revision=binding['revision'], artifact_digest=binding['artifact_digest']))
        common = dict(head=self.head, roles=digest(self.roles), generation=self.generation,
                      scope=case.policy['scope_digest'], policy=case.policy['policy_digest'], actor=self.actor)
        self.claims = [dict(issued_at=101, subject=digest(value), binding=common.copy(), expires_at=until)
                       for value, until in zip((self.receipt,self.sample,[self.receipt,self.sample]),
                                                (broker.store.load()['admitted_until'],110,106))]
        self.callbacks = OwnerCallbacks(case.store, case.collector, self.scope, self.actor,
                                        self.project, lambda db,capture,evidence:self.claims)
        self.clock = Mock(return_value=102)
        self.audit = Mock(return_value=None)
        self.service = self.open_service()
        self.service.recover()

    def project(self, db, plan):
        self.assertTrue(db.in_transaction)
        self.assertIsNot(db, self.case.store.db)
        if plan['environment']['configuration_digest'] != digest(self.roles):
            raise Rejected('ENVIRONMENT_CHANGED')
        return self.roles, self.generation

    def open_service(self):
        return SharedEvidence(connect=self.connect, current=self.callbacks.current,
                              verify_pair=self.callbacks.verify_pair, clock=self.clock, audit=self.audit)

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
        for key in ('actor','generation','scope','head','policy','roles'):
            binding = self.claims[1]['binding']
            old = binding[key]
            binding[key] = digest('other')
            with self.subTest(key=key), self.assertRaisesRegex(ValueError,'SHARED_PAIR_INVALID'):
                self.publish()
            binding[key] = old
        self.receipt['checkpoint_digest'] = digest('other')
        with self.assertRaisesRegex(ValueError,'SHARED_PAIR_INVALID'):
            self.publish()
        self.case.binding.invalid.add(self.case.plan['environment']['verification_receipt_digest'])
        with self.assertRaisesRegex(ValueError,'SHARED_HEAD_UNAVAILABLE'):
            self.publish()

    def test_expiry(self):
        self.publish()
        self.clock.return_value = 106
        with self.assertRaisesRegex(ValueError,'SHARED_EXPIRED'):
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
        self.claims[0]['expires_at'] = 102
        with self.assertRaisesRegex(ValueError,'SHARED_EXPIRED'):
            self.publish()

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
