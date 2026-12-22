"""Pinned export and supervised Base2 owner replay. All trust inputs are synthetic."""
from contextlib import closing, ExitStack
from copy import deepcopy
from hashlib import sha256
import os
import tempfile
import time
import unittest
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from pi_preview_endpoints import ConnectedFixture
import preview_health as health
from preview_health_endpoints import Policy
from preview_health_export import export, open_snapshot
from preview_health_host import HostProviders
from preview_health_inventory import Inventory
from preview_health_relay import SourceFence
from preview_health_remote import EvidenceCollector, EvidenceSource, native_capture
from preview_health_shared import SharedEvidence
from preview_health_supervisor import Supervisor
from project_preview_contract import canonical, digest, Refused
from scripts.python.pi_preview_shared import check_owner_startup, supervised_evidence


class SupervisedFixture(ConnectedFixture):
    def setUp(self):
        self.prepare_databases()
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = os.open(root.name, os.O_DIRECTORY)
        self.addCleanup(os.close,self.root)
        self.addCleanup(self.unlock_exports)
        self.stamp = deepcopy(self.owner.approved)
        self.roles = deepcopy(self.owner.roles)
        self.policies = deepcopy(self.owner.fixture.native_policy)
        self.now = 100
        self.current = self.owner.broker.reader()
        self.source_anchor = 0
        self.record_owner_anchor()
        self.export_generation()

    def unlock_exports(self):
        for name in os.listdir(self.root):
            if os.path.isdir(os.path.join('/proc/self/fd',str(self.root),name)):
                os.chmod(name,0o700,dir_fd=self.root)

    def record_owner_anchor(self):
        with closing(self.owner.connect()) as db:
            serial = db.execute('SELECT serial FROM capture_gate').fetchone()[0]
            event = db.execute('SELECT seq,at FROM preview_events ORDER BY seq DESC LIMIT 1').fetchone()
        self.anchor = self.owner.case.anchor.head(), serial, event

    def witness(self):
        return digest(self.stamp)

    def export_generation(self):
        self.host.witness = self.host.expected['witness'] = self.witness()
        # Derive the approved set from the protected input fixture before export.
        pages = {'routing-0.json': self.host.read('routing',0)}
        for kind, rows in self.host.rows.items():
            for index in range(len(rows)):
                pages[f'{kind}-{index}.json'] = self.host.read(kind,index)
        for key, blobs in self.owner.fixture.packet['images'].items():
            for kind, raw in blobs.items():
                pages[key+'.'+kind] = raw
        expected = {k:sha256(v).hexdigest() for k,v in pages.items()}
        receipt = export(self.root,self.providers,self.witness)
        self.assertEqual(receipt['pins'],expected)
        self.approval = digest(dict(version=1,witness=self.witness(),pins=expected,nonce=receipt['nonce']))
        self.manifest = receipt

    def collect(self, request):
        p = self.providers
        with open_snapshot(self.root,os.getuid(),self.manifest,self.approval,self.witness) as files:
            source = HostProviders(files.read,files.blob,p.expected,p.resolve_auth,p.environment,p.platforms)
            reader = Inventory(source.routing,source.network,source.instances,source.images,p.resolve_auth)
            return native_capture(request,reader,self.roles,self.policies,lambda:deepcopy(self.stamp),lambda:self.now)

    def policy(self):
        b = self.owner.broker
        scope = {k:b.policy[k] for k in ('scope_digest','policy_digest','audience','source')}
        scope.update(registration_head=self.current['head_digest'],registration_digest=digest(self.roles))
        approved = digest([self.endpoint,scope])
        return Policy(self.endpoint,scope,lambda:self.now,lambda binding:binding == approved)

    def supervisor(self,role,recovery_sid=None):
        source = role == 'source'
        policy = self.policy()
        fd = os.open(role+'.lock',os.O_CREAT|os.O_RDWR,0o600,dir_fd=self.root)
        self.addCleanup(os.close,fd)
        cfg = dict(version=1,role=role,enabled=False,endpoint=self.endpoint,
                   scope_pin=digest(policy.scope),policy_pin=policy.scope['policy_digest'],
                   identity_pin=self.pins[int(source)],peer_pin=self.pins[int(not source)],
                   inventory_pin=self.approval,issuer_pin=digest('fixture-issuer'))

        def verify(db,role):
            if source:
                if db.execute('SELECT count(*) FROM source_seen').fetchone()[0] != self.source_anchor:
                    return False
            else:
                check_owner_startup(db,self.owner.case.store,
                    lambda *values:None if values == self.anchor else False, recovery_sid=recovery_sid)

        def startup(db,role):
            if source:
                with open_snapshot(self.root,os.getuid(),self.manifest,self.approval,self.witness):
                    return
            self.assertEqual(self.owner.callbacks.current(db)[:2],
                             (self.current['head_digest'],digest(self.roles)))

        return Supervisor(role,cfg,fd,self.connect if source else self.owner.connect,
                          policy,verify,startup,lambda *_:None)

    def start(self):
        self.stack = ExitStack()
        self.open_wire()
        src, dst = self.supervisor('source'), self.supervisor('collector')
        self.addCleanup(self.stack.close)
        self.src = self.stack.enter_context(src)
        self.dst = self.stack.enter_context(dst)
        o = self.owner
        b = o.broker
        binding = deepcopy(o.binding)
        def measure():
            return health.collect(binding,o.actor,1,self.now,lambda role:dict(
                ready=True,revision=binding['revision'],artifact_digest=binding['artifact_digest']))
        self.source = self.src.compose(collect=self.collect,witness=lambda:deepcopy(self.stamp),measure=measure)
        self.c = self.dst.compose(wire=self.client,admission=b.store,peer=b.peer,producer=o.actor)
        self.service = supervised_evidence(self.dst,o.callbacks,SharedEvidence,lambda:self.now,o.audit)
        self.dst.run(lambda _:self.service.recover())
        request = b.store.issue(b.peer,self.now)
        self.now += 1
        self.receipt = self.frames(1,lambda c:c.capture(request,lambda r,raw:
            b.store.accept(b.peer,r,raw,self.now,reconciliation='fixture')))
        self.now += 1
        self.sample = self.frames(1,lambda c:c.observe(self.receipt))

    def frames(self,count,operation):
        def serve(source):
            for _ in range(count):
                source.serve_one(self.server)
        future = self.pool.submit(self.src.run,serve)
        try:
            return self.dst.run(operation)
        finally:
            future.result(timeout=7)

    def publish(self):
        return self.frames(2,lambda c:c.commit('publish',self.service,self.receipt,self.sample))

    def consume(self):
        return self.frames(2,lambda c:c.commit('consume',self.service,
                           self.receipt['registration_head'],self.sample['evidence_digest']))


class Supervised(SupervisedFixture, unittest.TestCase):
    def test_complete(self):
        self.start()
        with self.assertRaisesRegex(Refused,'REMOTE_FENCE_CHANGED'):
            self.source.fence.mutate(None,'routing')
        self.publish()
        self.assertFalse(self.consume()['execution_authorized'])

    def test_stale_snapshot_and_unapproved_manifest(self):
        with self.assertRaisesRegex(Refused,'EXPORT_STALE'):
            with open_snapshot(self.root,os.getuid(),self.manifest,digest('wrong'),self.witness):
                pass
        self.stamp['cursor'] += 1
        with self.assertRaisesRegex(Refused,'EXPORT_STALE'):
            with self.supervisor('source'):
                pass

    def test_interrupt_and_missing_inventory(self):
        with patch('preview_health_export.os.fsync',side_effect=OSError()):
            with self.assertRaisesRegex(Refused,'EXPORT_STORAGE'):
                export(self.root,self.providers,self.witness)
        self.host.rows['instances'].pop()
        with self.assertRaisesRegex(Refused,'HOST_INVENTORY_CHANGED'):
            export(self.root,self.providers,self.witness)

    def test_generation_change(self):
        self.start()
        self.publish()
        self.stamp['cursor'] += 1
        with self.assertRaisesRegex(Refused,'REMOTE_GENERATION_CHANGED'):
            self.consume()

    def test_rollback(self):
        self.anchor = (digest('other'),*self.anchor[1:])
        with self.assertRaisesRegex(Refused,'SUPERVISOR_FAILURE'):
            with self.supervisor('collector'):
                pass

    def test_lost_publication_ack_and_signed_recovery(self):
        self.start()
        sid = self.c.sid
        epoch = self.source.fence.epoch
        def lose_ack(source):
            source.serve_one(self.server)
            msg = self.server.receive(time.monotonic()+4)
            source.handle(msg)
            self.server.close()
            return digest(msg)
        future = self.pool.submit(self.src.run,lose_ack)
        with self.assertRaisesRegex(Refused,'WIRE_DISCONNECTED'):
            self.dst.run(lambda c:c.commit('publish',self.service,self.receipt,self.sample))
        last = future.result(timeout=6)
        self.stack.close()
        for role in ('source','collector'):
            with self.assertRaisesRegex(Refused,'SUPERVISOR_RECOVERY_REQUIRED'):
                with self.supervisor(role):
                    pass

        # Dedicated recovery peers operate under separate synthetic recovery authority.
        self.open_wire()
        fence = SourceFence(self.connect)
        source = EvidenceSource(self.policy(),fence,self.collect,lambda:self.stamp,None)
        b = self.owner.broker
        collector = EvidenceCollector(self.policy(),self.owner.connect,self.client,b.store,b.peer,self.owner.actor)
        signing = Ed25519PrivateKey.generate()
        verifier = signing.public_key()
        def attest(q,result):
            self.assertEqual(result['previous'],'PUBLISH-committed')
            self.assertEqual(result['sid'],sid)
            with closing(self.owner.connect()) as db:
                row = db.execute('SELECT state,owner_seq FROM collector_flow WHERE sid=?',(sid,)).fetchone()
                self.assertEqual(row,('invalidated',result['owner_sequence']))
                self.assertEqual(db.execute('SELECT code FROM preview_events WHERE seq=?',(row[1],)).fetchone(),('PUBLISH',))
                mark, code = db.execute('SELECT seq,code FROM preview_events ORDER BY seq DESC LIMIT 1').fetchone()
                self.assertEqual(code,'FLOW_INVALIDATED')
                self.assertGreater(mark,row[1])
            body = dict(challenge=q,high_water=mark,publication=row[1])
            return dict(body=body,signature=signing.sign(canonical(body)).hex())

        def verify(q,proof):
            body = proof['body']
            verifier.verify(bytes.fromhex(proof['signature']),canonical(body))
            self.assertEqual(body['challenge'],q)
            self.assertGreater(body['high_water'],body['publication'])
            self.assertEqual(q,dict(sid=sid,source_epoch=epoch,recovery_epoch=fence.epoch,
                                  step=2,last=last,binding=source.policy.binding,nonce=q['nonce']))

        future = self.pool.submit(source.recover_over,self.server,sid,verify)
        collector.respond_recovery(sid,attest)
        future.result(timeout=6)
        self.source_anchor = 1
        self.record_owner_anchor()
        self.now = 110
        self.stamp.update(epoch=digest('restart'),expires_at=116)
        self.export_generation()
        self.start()
        self.assertNotEqual(sid,self.c.sid)
        self.publish()
        self.assertFalse(self.consume()['execution_authorized'])
