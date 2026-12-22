"""Offline Base2 registration to OpenClaw acquisition acceptance."""
from copy import copy, deepcopy
import base64
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock

import test_preview_health_transaction as transaction
import pi_preview_trust as registration
import test_preview_health_acquisition as acquisition
from test_preview_health_native import capture_fixture, N
from scripts.python.pi_preview_build_statement import authenticate_dsse, verified_claims
from scripts.python.pi_preview_inspection import role_registrations
from scripts.python.pi_preview_status import canonical
from scripts.python.pi_preview_registration import digest, Registration, Rejected


class Integrated(unittest.TestCase):
    def setUp(self):
        case = self.case = registration.RegistrationTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.archive = Path(directory.name) / 'archive.sqlite'
        writer = sqlite3.connect(self.archive)
        self.addCleanup(writer.close)
        Registration.initialize_fixture(writer)
        case.store.db = writer
        records, self.native_policy, self.packet = capture_fixture()
        # Give the API its own original-byte OCI identity so swapping roles is observable.
        api = records['api']
        shared = self.packet['images'][api['artifact_digest']]
        config = shared['config'] + b' '
        manifest = json.loads(shared['manifest'])
        config_digest = hashlib.sha256(config).hexdigest()
        manifest['config'].update(size=len(config), digest='sha256:'+config_digest)
        blob = canonical(manifest)
        artifact = hashlib.sha256(blob).hexdigest()
        self.packet['images'][artifact] = dict(config=config, manifest=blob)
        self.packet['instances'][digest({'role':'api'})].update(manifest_digest=artifact, config_digest=config_digest)
        api.update(config_digest=config_digest, artifact_digest=artifact)
        self.routes, self.images, self.builds, self.policies = {}, {}, {}, {}
        self.bundles, self.authenticated = {}, {}
        self.check_current = Mock(return_value=None)
        for role, record in records.items():
            blob = self.packet['images'][record['artifact_digest']]['manifest']
            descriptor = dict(mediaType='application/vnd.oci.image.manifest.v1+json',
                              size=len(blob), digest='sha256:'+record['artifact_digest'])
            self.images[role] = descriptor, blob
            self.routes[role] = {k:record[k] for k in ('route_digest','network_digest','port','launch_digest','mount_digest')}
            builder = case.policy['builders'][role]
            predicate = dict(role=role, revision=case.plan['manifest']['revision'],
                             workflow_digest=builder['workflow_digest'], **case.inputs[role])
            signer = dict(issuer='fixture', subject=role, audience='fixture')
            self.builds[role] = dict(builder=builder['identity_digest'], inputs_digest=predicate['inputs_digest'])
            self.policies[role] = dict(predicate, signer=signer, manifest_bytes=blob, builder=builder['identity_digest'])
            statement = {'_type':'https://in-toto.io/Statement/v1','predicateType':'urn:base2:offline-build:v1',
                         'subject':[{'name':role,'digest':{'sha256':record['artifact_digest']}}], 'predicate':predicate}
            self.bundles[role] = role.encode()
            self.authenticated[role.encode()] = canonical(statement), signer

    def verify(self, role, bundle):
        return verified_claims(bundle, self.policies[role], authenticate=self.authenticated.__getitem__,
                               check_current=self.check_current)

    def prepare(self):
        return role_registrations(self.case.plan['manifest']['revision'], 'linux/amd64', self.builds,
                                  self.images, self.bundles, self.verify, self.routes)

    def register(self):
        manifest, records = self.prepare()
        plan = self.case.plan
        plan['manifest'] = manifest
        for role, artifact in manifest['components'].items():
            plan['builds'][role]['artifact_digest'] = artifact
        plan['environment'].update(release_digest=digest(manifest), configuration_digest=digest(records))
        self.case.issue(plan)
        self.case.store.write(self.case.writer, plan)
        return records

    def broker(self):
        records = self.register()
        collector = self.case.collector
        # Protected fixture projection: keyed by the verified environment commitment.
        projections = {digest(records): deepcopy(records)}
        def read_registration():
            with closing(sqlite3.connect(self.archive.as_uri()+'?mode=ro', uri=True)) as reader:
                loader = copy(self.case.store)
                loader.db = reader
                if hasattr(loader, 'with_connection'):
                    loader = loader.with_connection(reader)
                head, plan = loader.load_versioned(collector)
            binding = plan['environment']['configuration_digest']
            roles = deepcopy(projections[binding])
            artifacts = {role:record['artifact_digest'] for role,record in roles.items()}
            if digest(roles) != binding or artifacts != plan['manifest']['components']:
                raise Rejected('PROJECTION_INVALID')
            return dict(head_digest=head, roles=roles, scope_digest=plan['scope_digest'],
                        policy_digest=plan['policy_digest'])

        broker = acquisition.AcquisitionTests()
        broker.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(broker.tmp.cleanup)
        broker.reader = read_registration
        current = read_registration()
        broker.registered = current['roles']
        broker.policy = dict(mode='offline-only',source='fixture-source',audience='fixture-collector',
                             scope_digest=current['scope_digest'],policy_digest=current['policy_digest'],
                             versions={key:'fixture-v1' for key in acquisition.B.COVERAGE})
        broker.peer = {key:broker.policy[key] for key in ('source','audience','scope_digest','policy_digest')}
        broker.peer['session'] = digest('fixture-session')
        broker.auth = deepcopy
        broker.capture = Mock(return_value=None)
        broker.reconcile = Mock(return_value=None)
        broker.audit_records = []
        broker.audit = Mock(side_effect=broker.audit_records.append)
        broker.snap = N.NativeSource(Mock(capture=lambda:self.packet),records,self.native_policy).snapshot()
        broker.store = broker.open()
        self.addCleanup(lambda:broker.store.__exit__(None,None,None))
        broker.store.initialize_fixture()
        return broker

    def replace_registration(self, *, binding=None):
        head, old = self.case.store.load_versioned(self.case.collector)
        plan = deepcopy(old)
        plan.update(sequence=old['sequence']+1,base_state_digest=head,
                    owner_approval_digest=digest(['owner',head]))
        for role, receipt in list(plan['builds'].items()) + [('environment',plan['environment'])]:
            receipt['verification_receipt_digest'] = digest([head,role])
        if binding is not None:
            plan['environment']['configuration_digest'] = binding
        self.case.issue(plan)
        self.case.store.write(self.case.writer,plan)

    def test_register_reopen_admit_then_refuse_checkpoint_loss(self):
        broker = self.broker()
        request = broker.store.issue(broker.peer,100)
        self.assertEqual(request['registration_digest'], digest(broker.registered))
        self.assertEqual(request['registration_head'], self.case.anchor.head())
        result = broker.store.accept(broker.peer,request,canonical(broker.envelope(request,101)),101,
                                     reconciliation='fixture')
        self.assertTrue(result['fresh_observation_required'])
        self.assertFalse(result['execution_authorized'])
        request = broker.store.issue(broker.peer,110)
        envelope = broker.envelope(request,111,True)
        envelope['journal']['retention_floor'] = envelope['payload']['stream']['cursor']+1
        with self.assertRaisesRegex(ValueError,'CAPTURE_RETENTION_LOSS'):
            broker.store.accept(broker.peer,request,canonical(envelope),111)
        self.assertTrue(broker.store.load()['blocked'])

    def test_replaced_pending_head_audit_failure_survives_restart(self):
        broker = self.broker()
        request = broker.store.issue(broker.peer,100)
        self.replace_registration()
        self.assertEqual(digest(broker.reader()['roles']),request['registration_digest'])
        broker.audit.side_effect = OSError('synthetic')
        with self.assertRaisesRegex(ValueError,'CAPTURE_REGISTRATION_HEAD_CHANGED') as error:
            broker.store.accept(broker.peer,request,b'{}',101)
        self.assertIn('CAPTURE_FAILURE_AUDIT_UNAVAILABLE', error.exception.__notes__)
        broker.capture.assert_not_called()
        broker.store.__exit__(None,None,None)
        broker.store = broker.open()
        state = broker.store.load()
        self.assertTrue(state['blocked'])
        self.assertEqual(state['watermark'], state['sequence'])
        self.assertEqual(state['failures'][-1]['code'], error.exception.code)
        broker.audit.assert_called_once_with(state['failures'][-1])

    def test_revoked_pending(self):
        broker = self.broker()
        request = broker.store.issue(broker.peer,100)
        state = self.case.store._chain(self.case.anchor.head())[0]['state']
        self.case.revoke(state)
        with self.assertRaisesRegex(ValueError,'CAPTURE_REGISTRATION_REVOKED_OR_MISSING'):
            broker.store.accept(broker.peer,request,b'{}',101)
        broker.capture.assert_not_called()

    def test_verified_plan_without_protected_projection_refuses(self):
        broker = self.broker()
        self.replace_registration(binding=digest('unmapped environment'))
        with self.assertRaisesRegex(ValueError,'CAPTURE_REGISTRATION_UNAVAILABLE'):
            broker.store.issue(broker.peer,100)
        self.assertTrue(broker.store.load()['blocked'])

    def test_missing_and_unavailable_head(self):
        broker = self.broker()
        self.case.anchor.value = digest('missing')
        with self.assertRaisesRegex(ValueError,'CAPTURE_REGISTRATION_UNAVAILABLE'):
            broker.store.issue(broker.peer,100)
        self.case.anchor.head = Mock(side_effect=OSError('offline'))
        with self.assertRaisesRegex(ValueError,'CAPTURE_REGISTRATION_UNAVAILABLE'):
            broker.store.issue(broker.peer,101)

    def test_replay_after_restart_invalidates_cached_use(self):
        broker = self.broker()
        request = broker.store.issue(broker.peer,100)
        receipt = broker.store.accept(broker.peer,request,canonical(broker.envelope(request,101)),101,
                                      reconciliation='fixture')
        broker.store.__exit__(None,None,None)
        broker.store = broker.open()
        with self.assertRaisesRegex(ValueError,'CAPTURE_REPLAY_OR_SESSION'):
            broker.store.accept(broker.peer,request,b'{}',102)
        with self.assertRaisesRegex(ValueError,'CAPTURE_ADMISSION_SUPERSEDED'):
            broker.store.check_admission(broker.peer,receipt,102)

    def test_cached_use_rechecks_replacement(self):
        broker = self.broker()
        receipt = broker.bootstrap()
        self.replace_registration()
        with self.assertRaisesRegex(ValueError,'CAPTURE_REGISTRATION_HEAD_CHANGED'):
            broker.store.check_admission(broker.peer,receipt,102)

    def test_replacement_during_verification(self):
        broker = self.broker()
        broker.capture.side_effect = lambda *_: self.replace_registration()
        with self.assertRaisesRegex(ValueError,'CAPTURE_REGISTRATION_HEAD_CHANGED'):
            broker.bootstrap()
        self.assertTrue(broker.store.load()['blocked'])

    def test_replacement_at_publication(self):
        broker = self.broker()
        save = broker.store.save
        def publish(state):
            save(state)
            if state['checkpoint'] and not state['blocked']:
                self.replace_registration()
        broker.store.save = publish
        with self.assertRaisesRegex(ValueError,'CAPTURE_REGISTRATION_HEAD_CHANGED'):
            broker.bootstrap()
        state = broker.store.load()
        self.assertTrue(state['blocked'])
        self.assertEqual(state['watermark'],state['sequence'])

    def sign_builds(self):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

        trusted = {}
        for role, token in self.bundles.items():
            payload, signer = self.authenticated[token]
            key = Ed25519PrivateKey.generate()
            trusted[role] = key.public_key(), signer
            from hashlib import sha256
            self.policies[role]['key_digest'] = sha256(key.public_key().public_bytes_raw()).hexdigest()
            message = b'DSSEv1 28 application/vnd.in-toto+json %d ' % len(payload) + payload
            self.bundles[role] = canonical(dict(payloadType='application/vnd.in-toto+json',
                payload=base64.b64encode(payload).decode(),
                signatures=[dict(sig=base64.b64encode(key.sign(message)).decode())]))

        def verify(role, bundle):
            return verified_claims(bundle, self.policies[role],
                authenticate=lambda raw:authenticate_dsse(raw,*trusted[role]), check_current=self.check_current)

        self.trusted_keys = trusted
        self.verify = verify

    def test_signed_two_role_promotion(self):
        from cryptography.exceptions import InvalidSignature
        self.sign_builds()
        self.register()
        self.bundles['api'] = self.bundles['frontend']
        with self.assertRaises(InvalidSignature):
            self.prepare()

    def test_build_refusals(self):
        for role in self.policies:
            policy = self.policies[role]
            for key, wrong in [('workflow_digest','0'*64),('platform','linux/other'),
                               ('manifest_bytes',b'config'),('manifest_bytes',b'index')]:
                with self.subTest(role=role,key=key):
                    self.policies[role] = dict(policy) | {key:wrong}
                    with self.assertRaises(ValueError):
                        self.prepare()
            self.policies[role] = policy
        self.bundles['api'] = self.bundles['frontend']
        with self.assertRaises(ValueError):
            self.prepare()

    def test_stale_revocation_and_modified_original_bytes(self):
        self.check_current.side_effect = Rejected('REVOCATION_STALE')
        with self.assertRaisesRegex(Rejected,'REVOCATION_STALE'):
            self.prepare()
        self.check_current.side_effect = None
        descriptor, blob = self.images['api']
        self.images['api'] = descriptor, blob+b' '
        with self.assertRaises(ValueError):
            self.prepare()

    def test_environment_and_archived_head_refusals(self):
        self.register()
        ref = self.case.plan['environment']['verification_receipt_digest']
        self.case.binding.invalid.add(ref)
        with self.assertRaisesRegex(Rejected,'RECEIPT_INVALID'):
            self.case.store.load(self.case.collector)
        self.case.anchor.value = digest('absent')
        with self.assertRaisesRegex(Rejected,'ANCHOR_RECORD_UNAVAILABLE'):
            self.case.store.load(self.case.collector)


    def test_restored_file_refuses_after_independent_revocation(self):
        self.register()
        writer = self.case.store.db
        backup_path = self.archive.with_suffix('.backup')
        with sqlite3.connect(backup_path) as backup:
            writer.backup(backup)
        backup.close()
        state = self.case.store._chain(self.case.anchor.head())[0]['state']
        self.case.revoke(state)
        restored = sqlite3.connect(backup_path.as_uri()+'?mode=ro', uri=True)
        self.addCleanup(restored.close)
        self.case.store.db = restored
        with self.assertRaisesRegex(Rejected, 'ANCHOR_RECORD_UNAVAILABLE'):
            self.case.store.load(self.case.collector)

    def test_separate_file_head_and_audit_survive_archive_reopen(self):
        def connect(name):
            connection = sqlite3.connect(self.archive.with_name(name))
            self.addCleanup(connection.close)
            return connection

        head_db = connect('head')
        rival = connect('head')
        journal = connect('journal')
        genesis = self.case.anchor.head()
        with head_db:
            head_db.execute('CREATE TABLE current (id INTEGER PRIMARY KEY CHECK(id=1), value TEXT NOT NULL)')
            head_db.execute('INSERT INTO current VALUES(1,?)', (genesis,))
        with journal:
            journal.execute('CREATE TABLE failures (operation TEXT, cause TEXT)')

        class Head:
            def head(self):
                return head_db.execute('SELECT value FROM current WHERE id=1').fetchone()[0]

            def compare_and_swap(self, old, new):
                with head_db:
                    updated = head_db.execute('UPDATE current SET value=? WHERE id=1 AND value=?', (new, old))
                    if updated.rowcount != 1:
                        raise Rejected('CAS_CONFLICT')

        class Audit:
            def append(self, operation, cause):
                with journal:
                    journal.execute('INSERT INTO failures VALUES(?,?)', (operation, cause))

        self.case.store.anchor = Head()
        self.case.store.audit = Audit()
        old = rival.execute('SELECT value FROM current').fetchone()[0]
        self.register()
        with rival:
            update = rival.execute('UPDATE current SET value=? WHERE value=?', (digest('rival'), old))
            self.assertEqual(update.rowcount, 0)
        with self.assertRaises(PermissionError):
            self.case.store.load(self.case.writer)
        self.assertEqual(connect('journal').execute('SELECT * FROM failures').fetchall(),
                         [('read', 'PEER_AUTHORIZATION_FAILED')])
        self.assertEqual(connect('head').execute('SELECT value FROM current').fetchone()[0],
                         self.case.store.load_versioned(self.case.collector)[0])


class IntegratedTransactions(unittest.TestCase):
    # Replay the pinned interleavings and fault injections with Base2-derived inputs.
    ordered = transaction.TransactionTests.ordered
    refuse = transaction.TransactionTests.refuse

    def setUp(self):
        fixture = Integrated()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        broker = fixture.broker()
        current = broker.reader()
        self.head = current['head_digest']
        self.roles = digest(current['roles'])
        self.admission = broker.bootstrap()
        broker.store.check_admission(broker.peer, self.admission, 101)
        self.assertEqual(self.admission['registration_head'], self.head)
        self.assertEqual(self.admission['registration_digest'], self.roles)
        expected = deepcopy(self.admission)
        self.pub = digest(['publication', self.head])
        self.obs = digest(['synthetic-observation', expected, 101, 106])

        def verify(receipt, observation, now, expires_at):
            if (receipt != expected or observation != self.obs
                    or not 101 <= now < expires_at <= 106):
                raise ValueError('invalid synthetic observation')

        self.verify = Mock(side_effect=verify)
        self.audit = Mock(return_value=None)
        self.store = transaction.FixtureAuthority(verify_observation=self.verify, audit_failure=self.audit)
        self.addCleanup(self.store.close)
        # Only the disposable authority orders mutations after this initialization.
        self.store.owner_replace(None, self.head, self.roles, 101)

    def publish(self):
        return self.store.publish(self.pub, self.admission, self.obs, 101, 106)

    def test_expiry_and_observation_binding(self):
        self.refuse('AUTHORITY_OBSERVATION_INVALID', lambda: self.store.publish(
            self.pub, self.admission, digest('unrelated'), 101, 106))
        self.publish()
        self.refuse('AUTHORITY_EXPIRED', lambda: self.store.consume(self.pub, self.head, 106))

    def test_identical_roles_replacement_before_publication(self):
        transaction.TransactionTests.test_identical_roles_replacement_before_publication(self)

    def test_revocation_before_publication(self):
        transaction.TransactionTests.test_revocation_before_publication(self)

    def test_revocation_between_publish_and_consume(self):
        transaction.TransactionTests.test_revocation_between_publish_and_consume(self)

    def test_competing_replacement_commits_first(self):
        transaction.TransactionTests.test_competing_replacement_commits_first(self)

    def test_competing_publication_commits_first(self):
        transaction.TransactionTests.test_competing_publication_commits_first(self)

    def test_competing_revocation_commits_before_consume(self):
        transaction.TransactionTests.test_competing_revocation_commits_before_consume(self)

    def test_competing_consume_commits_before_revocation(self):
        transaction.TransactionTests.test_competing_consume_commits_before_revocation(self)

    def test_consumption_replay_after_reopen(self):
        transaction.TransactionTests.test_consumption_replay_after_reopen(self)

    def test_audit_failure_preserves_original_and_durable_watermark(self):
        transaction.TransactionTests.test_audit_failure_preserves_original_and_durable_watermark(self)

    def test_storage_failure_preserves_cause_and_poison_requires_reopen(self):
        transaction.TransactionTests.test_storage_failure_preserves_cause_and_poison_requires_reopen(self)

    def test_lost_commit_ack_is_not_retried_as_success(self):
        transaction.TransactionTests.test_lost_commit_ack_is_not_retried_as_success(self)
