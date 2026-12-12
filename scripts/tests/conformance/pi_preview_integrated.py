"""Offline Base2 registration to OpenClaw acquisition acceptance."""
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock

import pi_preview_trust as registration
import test_preview_health_acquisition as acquisition
from test_preview_health_native import capture_fixture, N
from scripts.python.pi_preview_build_statement import verified_claims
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

    def test_register_reopen_admit_then_refuse_checkpoint_loss(self):
        records = self.register()
        reader = sqlite3.connect(self.archive.as_uri()+'?mode=ro', uri=True)
        self.addCleanup(reader.close)
        self.case.store.db = reader
        head, loaded = self.case.store.load_versioned(self.case.collector)
        self.assertEqual(head, self.case.anchor.head())
        self.assertEqual(loaded['environment']['configuration_digest'], digest(records))
        with self.assertRaises(sqlite3.OperationalError):
            reader.execute('DELETE FROM records')
        broker = acquisition.AcquisitionTests()
        self.addCleanup(broker.doCleanups)
        broker.setUp()
        broker.store.__exit__(None,None,None)
        broker.tmp = tempfile.TemporaryDirectory()
        broker.addCleanup(broker.tmp.cleanup)
        broker.registered = records
        for key in ('scope_digest','policy_digest'):
            broker.policy[key] = broker.peer[key] = loaded[key]
        broker.snap = N.NativeSource(Mock(capture=lambda:self.packet),records,self.native_policy).snapshot()
        broker.store = broker.open()
        broker.store.initialize_fixture()
        request = broker.store.issue(broker.peer,100)
        self.assertEqual(request['registration_digest'], digest(records))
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
