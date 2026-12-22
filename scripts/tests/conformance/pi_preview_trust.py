"""Cross-repo offline store tests. All identities/receipts and the anchor are test doubles."""
from copy import deepcopy
import sqlite3
import unittest

from test_preview_health_trust_plan import T, trust_fixture
from scripts.python.pi_preview_registration import Registration, Rejected, digest


class FixtureAnchor:
    def __init__(self, genesis):
        self.value = digest(genesis)

    def head(self):
        return self.value

    def compare_and_swap(self, old, new):
        if old != self.value:
            raise Rejected('CAS_CONFLICT')
        self.value = new


class FixtureTrust:
    def __init__(self):
        self.claims = {}
        self.invalid = set()
        self.now = 10

    def authorize(self, peer, identity):
        if peer != identity or peer in self.invalid:
            raise PermissionError

    def verify(self, reference, purpose, expected):
        row = self.claims.get((reference,purpose))
        if (row is None or row['claims'] != expected or reference in self.invalid
                or not row['signature_valid'] or not row['issued'] <= self.now < row['expires']):
            raise Rejected('RECEIPT_INVALID')

    def add(self, ref, purpose, claims):
        self.claims[ref,purpose] = dict(claims=deepcopy(claims),signature_valid=True,issued=5,expires=30)


class RegistrationTests(unittest.TestCase):
    def setUp(self):
        self.policy,self.genesis,self.plan = trust_fixture()
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        Registration.initialize_fixture(self.db)
        self.anchor = FixtureAnchor(self.genesis)
        self.trust = FixtureTrust()
        self.inputs = {r:dict(platform='linux/amd64',inputs_digest=digest(r)) for r in ('frontend','api')}
        self.binding = FixtureTrust()
        self.failures = []
        class Audit:
            def append(_, operation, cause):
                self.failures.append((operation, cause))
        self.audit = Audit()
        self.store = Registration(self.db,self.policy,self.genesis,self.anchor,self.trust,T.review_plan,self.inputs, environment=self, audit=self.audit)
        self.writer=self.policy['registration_writer']
        self.collector=self.policy['collector']
        self.recovery=self.policy['recovery_authority']
        self.issue(self.plan)

    def verify(self, reference, expected):
        self.binding.verify(reference, 'environment', expected)

    def issue(self,p):
        common={k:p[k] for k in ('scope_digest','policy_digest','epoch')}
        owner=p['owner_approval_digest']
        self.trust.add(owner,'owner',{'intent_digest':digest({k:v for k,v in p.items() if k!='owner_approval_digest'})})
        if p['action']=='revoke':
            return
        common['release_digest']=digest(p['manifest'])
        for role,b in p['builds'].items():
            claim={k:v for k,v in b.items() if k!='verification_receipt_digest'}
            self.trust.add(b['verification_receipt_digest'],'build',claim | common | self.inputs[role])
        env=p['environment']
        self.binding.add(env['verification_receipt_digest'],'environment',
                       common | {k:v for k,v in env.items() if k!='verification_receipt_digest'})
        if p['action']=='recover':
            self.trust.add(owner,'reconciled',common | {'base_state_digest':p['base_state_digest']})

    def revoke(self, state=None):
        if state is None:
            state=self.store.write(self.writer,self.plan)
        p=self.plan | dict(action='revoke',base_state_digest=digest(state),sequence=9,
                           owner_approval_digest=digest('second approval'),manifest=None,builds=None,environment=None)
        self.issue(p)
        return self.store.write(self.writer,p)

    def recovery_plan(self,state):
        p=deepcopy(self.plan)
        p.update(action='recover',base_state_digest=digest(state),sequence=10,epoch=digest('epoch2'),
                 writer_identity=self.recovery,owner_approval_digest=digest('third approval'))
        for i,b in enumerate([*p['builds'].values(),p['environment']]):
            b['verification_receipt_digest']=digest(['fresh',i])
        self.issue(p)
        return p

    def test_register_and_current_only_read(self):
        self.store.write(self.writer,self.plan)
        self.assertEqual(self.store.load(self.collector),self.plan)
        self.binding.invalid.add(self.plan['environment']['verification_receipt_digest'])
        with self.assertRaises(Rejected):
            self.store.load(self.collector)

    def test_each_build_binding_and_environment_must_match(self):
        for role in ('frontend','api','environment'):
            ref=(self.plan['environment'] if role=='environment' else self.plan['builds'][role])['verification_receipt_digest']
            row=(self.binding if role=='environment' else self.trust).claims[ref,'environment' if role=='environment' else 'build']
            for key in row['claims']:
                old=row['claims'][key]
                row['claims'][key]=digest('other')
                with self.subTest(role=role,key=key),self.assertRaises(Rejected):
                    self.store.write(self.writer,self.plan)
                row['claims'][key]=old
                self.assertEqual(self.anchor.head(),digest(self.genesis))

    def test_bad_signature_expiry_revocation_and_unauthenticated_read(self):
        ref=self.plan['owner_approval_digest']
        for change in [dict(signature_valid=False),dict(expires=10),dict(issued=11)]:
            row=self.trust.claims[ref,'owner']; old=row.copy();row.update(change)
            with self.assertRaises(Rejected):
                self.store.write(self.writer,self.plan)
            row.update(old)
        self.trust.invalid.add(ref)
        with self.assertRaises(Rejected):
            self.store.write(self.writer,self.plan)
        with self.assertRaises(PermissionError):
            self.store.write(self.collector,self.plan)
        with self.assertRaises(PermissionError):
            self.store.load(self.writer)
        self.assertEqual(self.anchor.head(),digest(self.genesis))

    def test_conflict_after_prepare_never_publishes_or_spends_approval(self):
        original=self.anchor.compare_and_swap
        def conflict(old,new):
            raise Rejected('CAS_CONFLICT')
        self.anchor.compare_and_swap=conflict
        with self.assertRaises(Rejected):
            self.store.write(self.writer,self.plan)
        with self.assertRaises(Rejected):
            self.store.load(self.collector)
        self.anchor.compare_and_swap=original
        self.store.write(self.writer,self.plan)
        with self.assertRaises(ValueError):
            self.store.write(self.writer,self.plan)
        self.assertEqual(self.db.execute('SELECT count(*) FROM records').fetchone(),(1,))

    def test_interleaved_writers_only_one_wins(self):
        rival=deepcopy(self.plan)
        rival['owner_approval_digest']=digest('rival approval')
        self.issue(rival)
        original=self.anchor.compare_and_swap
        def interleave(old,new):
            self.anchor.compare_and_swap=original
            self.store.write(self.writer,rival)
            original(old,new)
        self.anchor.compare_and_swap=interleave
        with self.assertRaisesRegex(Rejected,'CAS_CONFLICT'):
            self.store.write(self.writer,self.plan)
        self.assertEqual(self.store.load(self.collector),rival)

    def test_revocation_reconciliation_and_recovery(self):
        state=self.revoke()
        with self.assertRaises(Rejected):
            self.store.load(self.collector)
        p=self.recovery_plan(state)
        ref=p['owner_approval_digest']
        del self.trust.claims[ref,'reconciled']
        with self.assertRaises(Rejected):
            self.store.write(self.recovery,p)
        self.issue(p)
        with self.assertRaises(PermissionError):
            self.store.write(self.writer,p)
        reused=deepcopy(p)
        reused['builds']['api']['verification_receipt_digest']=self.plan['builds']['api']['verification_receipt_digest']
        with self.assertRaisesRegex(Rejected,'RECEIPT_REUSED'):
            self.store.write(self.recovery,reused)
        self.store.write(self.recovery,p)
        self.assertEqual(self.store.load(self.collector),p)
        self.assertEqual(self.db.execute('SELECT count(*) FROM records').fetchone(),(3,))
        self.assertTrue(self.failures)

    def test_backup_before_revocation_cannot_restore_access(self):
        state=self.store.write(self.writer,self.plan)
        old=self.db.serialize()
        self.revoke(state)
        current=self.anchor.head()
        self.db.deserialize(old)
        with self.assertRaisesRegex(Rejected,'ANCHOR_RECORD_UNAVAILABLE'):
            self.store.load(self.collector)
        with self.assertRaises(Rejected):
            self.store.write(self.writer,self.plan)
        self.assertEqual(self.anchor.head(),current)

    def test_peer_denial_before_head_access_and_double_failure(self):
        def forbidden():
            self.fail('denied peer reached head')
        self.anchor.head = forbidden
        with self.assertRaises(PermissionError):
            self.store.load(self.writer)
        self.assertEqual(self.failures, [('read', 'PEER_AUTHORIZATION_FAILED')])
        def unavailable(operation, cause):
            raise OSError('synthetic sink failure')
        self.audit.append = unavailable
        with self.assertRaises(PermissionError) as failure:
            self.store.write(self.collector, self.plan)
        self.assertIn('REGISTRATION_FAILURE_AUDIT_UNAVAILABLE', failure.exception.__notes__)

    def test_lost_acknowledgment_cannot_republish_after_reopen(self):
        publish = self.anchor.compare_and_swap
        def lose_ack(old, new):
            publish(old, new)
            raise OSError('synthetic lost acknowledgment')
        self.anchor.compare_and_swap = lose_ack
        with self.assertRaisesRegex(OSError, 'lost acknowledgment'):
            self.store.write(self.writer, self.plan)
        self.anchor.compare_and_swap = publish
        reopened = Registration(self.db, self.policy, self.genesis, self.anchor, self.trust,
                                T.review_plan, self.inputs, environment=self, audit=self.audit)
        self.assertEqual(reopened.load(self.collector), self.plan)
        with self.assertRaises(ValueError):
            reopened.write(self.writer, self.plan)
        self.assertEqual(self.failures, [('write', 'REGISTRATION_WRITE_FAILED')] * 2)

    def test_read_only_loader_and_independent_environment(self):
        self.store.write(self.writer, self.plan)
        self.db.execute('PRAGMA query_only=ON')
        class ReaderHead:
            head = self.anchor.head
        self.store.anchor = ReaderHead()
        self.assertEqual(self.store.load(self.collector), self.plan)
        self.trust.claims.update(self.binding.claims)
        self.binding.claims.clear()
        with self.assertRaisesRegex(Rejected, 'RECEIPT_INVALID'):
            self.store.load(self.collector)
        self.assertEqual(self.failures, [('read', 'REGISTRATION_READ_FAILED')])

    def test_duplicate_archive_member(self):
        self.store.write(self.writer,self.plan)
        body = self.db.execute('SELECT body FROM records').fetchone()[0]
        self.db.execute('UPDATE records SET body=?',(b'{"state":null,'+body[1:],))
        with self.assertRaisesRegex(Rejected,'ARCHIVE_INVALID'):
            self.store.load(self.collector)

    def test_interrupted_insert_and_corruption(self):
        self.db.execute("CREATE TRIGGER stop BEFORE INSERT ON records BEGIN SELECT RAISE(ABORT,'synthetic'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.write(self.writer,self.plan)
        self.assertEqual(self.anchor.head(),digest(self.genesis))
        self.db.execute('DROP TRIGGER stop')
        self.store.write(self.writer,self.plan)
        self.db.execute("UPDATE records SET body='{}'")
        with self.assertRaises((KeyError,Rejected)):
            self.store.load(self.collector)


if __name__=='__main__':
    unittest.main()
