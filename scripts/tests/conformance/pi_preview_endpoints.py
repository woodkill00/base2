"""Two connected synthetic peers with independent durable correlation."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
import os
import socket
import sqlite3
import tempfile
import time
import unittest

from pi_preview_relay import HostFixture
from scripts.python.pi_preview_registration import Rejected
from preview_health_endpoints import Source, Collector, Policy, install_source, install_collector
from preview_health_package import SnapshotFiles
from preview_health_relay import SourceFence, install_holds
from preview_health_wire import connected
from project_preview_contract import digest, Refused
from scripts.python.pi_preview_shared import connect_existing, check_owner_startup


class ConnectedFixture(HostFixture):
    endpoint = 'source.example.invalid'

    def prepare_databases(self):
        self.prepare_owner()
        self.contexts[0].hostname_checks_common_name = False
        self.pool = ThreadPoolExecutor(max_workers=2)
        self.addCleanup(self.pool.shutdown)
        path = getattr(self, 'source_path', self.owner.fixture.archive.with_name('source.db'))
        with closing(sqlite3.connect(path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            install_holds(db)
            install_source(db)
        self.connect = lambda:connect_existing(path)
        with closing(self.owner.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            install_collector(db)

    def open_wire(self):
        client, server = socket.socketpair()
        handshake = self.pool.submit(connected,server,self.contexts[1],server=True,
                                     endpoint=self.endpoint,peer_pin=self.pins[0])
        self.client = connected(client,self.contexts[0],server=False,endpoint=self.endpoint,peer_pin=self.pins[1])
        self.addCleanup(self.client.close)
        self.server = handshake.result(timeout=5)
        self.addCleanup(self.server.close)


class ConnectedOwner(ConnectedFixture, unittest.TestCase):
    def setUp(self):
        self.prepare_databases()
        self.fence = SourceFence(self.connect)
        self.start(100)

    def export(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        fd = os.open(root.name, os.O_DIRECTORY | os.O_RDONLY)
        self.addCleanup(os.close, fd)
        pins = {}

        def put(name, raw):
            with os.fdopen(os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                                   0o600, dir_fd=fd), 'wb') as file:
                file.write(raw)
            pins[name] = sha256(raw).hexdigest()

        self.host.witness = self.host.expected['witness'] = digest(self.owner.approved)
        put('routing-0.json', self.host.read('routing', 0))
        for kind, rows in self.host.rows.items():
            for index in range(len(rows)):
                put(f'{kind}-{index}.json', self.host.read(kind,index))
        for key, blobs in self.owner.fixture.packet['images'].items():
            for kind, raw in blobs.items():
                put(key+'.'+kind,raw)
        self.files = SnapshotFiles(fd,os.getuid(),pins)
        self.providers.read = self.files.read
        self.providers.blob = self.files.blob

    def start(self, start):
        self.export()
        owner = self.owner
        broker = owner.broker
        owner.clock.return_value = start+1
        self.request = broker.store.issue(broker.peer,start)
        current = broker.reader()
        scope = {key:broker.policy[key] for key in ('scope_digest','policy_digest','source','audience')}
        scope.update(registration_head=current['head_digest'], registration_digest=digest(current['roles']))
        approved = digest([self.endpoint,scope])
        def policy():
            return Policy(self.endpoint,scope,owner.clock,lambda binding:binding == approved)

        self.open_wire()
        self.source = Source(policy(),self.fence,owner.collect)
        self.collector = Collector(policy(),owner.connect,self.client)
        owner.service = owner.open_service()
        owner.service.commit_fence = self.collector
        owner.service.recover()
        owner.receipt = self.frames(1,lambda:self.collector.capture(self.request,
            lambda r,raw:broker.store.accept(broker.peer,r,raw,start+1,reconciliation='fixture')))
        owner.head = owner.receipt['registration_head']
        owner.clock.return_value = start+2
        owner.sample = owner.guard.observe(owner.receipt)

    def frames(self, count, action):
        def serve():
            for _ in range(count):
                self.source.serve_one(self.server)
        future = self.pool.submit(serve)
        try:
            return action()
        finally:
            future.result(timeout=8)

    def publish(self):
        return self.collector.commit('publish',self.owner.service,self.owner.receipt,self.owner.sample)

    def consume(self):
        return self.collector.commit('consume',self.owner.service,self.owner.head,
                                     self.owner.sample['evidence_digest'])

    def state(self):
        with closing(self.owner.connect()) as db:
            return db.execute('SELECT state,owner_seq FROM collector_flow WHERE sid=?',
                              (self.collector.sid,)).fetchone()

    def test_startup_gate(self):
        with closing(self.owner.connect()) as db:
            db.execute('BEGIN IMMEDIATE')
            with self.assertRaisesRegex(Rejected,'FLOW_RECOVERY_REQUIRED'):
                check_owner_startup(db,self.owner.case.store,lambda *_:None)
        self.frames(2,self.publish)
        self.frames(2,self.consume)
        with closing(self.owner.connect()) as db:
            db.execute('BEGIN IMMEDIATE')
            with self.assertRaises(Rejected):
                check_owner_startup(db,self.owner.case.store,lambda *_:False)
            check_owner_startup(db,self.owner.case.store,lambda head,*_:self.assertEqual(head,self.owner.head))
            db.execute('UPDATE collector_flow SET owner_seq=NULL')
            with self.assertRaisesRegex(Rejected,'OWNER_HISTORY_INVALID'):
                check_owner_startup(db,self.owner.case.store,lambda *_:None)

    def test_complete(self):
        self.frames(2,self.publish)
        result = self.frames(2,self.consume)
        self.assertFalse(result['execution_authorized'])
        self.assertEqual(self.state(),('done',result['sequence']))

    def test_replacement(self):
        self.projections[digest([self.owner.head,'environment'])] = next(iter(self.projections.values()))
        self.owner.fixture.replace_registration()
        with self.assertRaisesRegex(Refused,'SHARED_HEAD_CHANGED'):
            self.frames(1,self.publish)

    def test_revoked(self):
        self.frames(2,self.publish)
        self.owner.revoke()
        with self.assertRaisesRegex(Refused,'SHARED_REVOKED'):
            self.frames(1,self.consume)

    def test_delayed_ack_and_expired_hold(self):
        receive = self.client.receive
        def late(deadline):
            reply = receive(deadline)
            self.owner.clock.return_value = 106
            return reply
        self.client.receive = late
        with self.assertRaisesRegex(Refused,'FLOW_EXPIRED'):
            self.frames(1,self.publish)
        self.assertEqual(self.state(),('PUBLISH-intent',None))
        with self.assertRaisesRegex(Refused,'REMOTE_FENCE_CHANGED'):
            self.fence.mutate(self.owner.guard,'routing')

    def test_final_ack_loss(self):
        self.frames(2,self.publish)
        def interrupt():
            self.source.serve_one(self.server)
            msg = self.server.receive(time.monotonic()+4)
            ack = self.source.handle(msg)
            self.server.close()
            return msg, ack
        future = self.pool.submit(interrupt)
        with self.assertRaisesRegex(Refused,'WIRE_DISCONNECTED'):
            self.consume()
        msg, ack = future.result(timeout=6)
        self.assertEqual(self.source.handle(msg),ack)
        state, seq = self.state()
        self.assertEqual(state,'CONSUME-committed')
        with closing(self.owner.connect()) as db:
            self.assertEqual(db.execute("SELECT seq FROM preview_events WHERE code='CONSUME'").fetchall(),[(seq,)])
        with closing(self.connect()) as db:
            self.fence.check(db,None)
        with self.assertRaisesRegex(Refused,'FLOW_SEQUENCE'):
            self.consume()

    def test_restart_reconcile_and_reacquire(self):
        self.frames(2,self.publish)
        self.server.close()
        with self.assertRaisesRegex(Refused,'WIRE_DISCONNECTED'):
            self.consume()
        sid = self.collector.sid
        previous = self.fence.epoch
        self.fence = SourceFence(self.connect)
        source = Source(self.source.policy,self.fence,self.owner.collect)
        with self.assertRaisesRegex(Refused,'FLOW_RECOVERY_REQUIRED'):
            source.reconcile(sid,lambda proof:False)
        record = Collector.invalidate(self.owner.connect,sid,self.owner.clock)
        self.assertEqual(record['previous'],'CONSUME-intent')
        with closing(self.connect()) as db:
            step, last = db.execute('SELECT step,last FROM source_flow WHERE sid=?',(sid,)).fetchone()
        def verify(proof):
            self.assertEqual(proof,dict(sid=sid,source_epoch=previous,step=step,last=last,
                recovery_epoch=self.fence.epoch,binding=source.policy.binding))
            self.assertEqual(self.state()[0],'invalidated')
        source.reconcile(sid,verify)
        self.owner.stamp.update(epoch=digest('fresh'),expires_at=116)
        self.owner.approved = self.owner.stamp.copy()
        self.owner.guard.recover()
        self.start(110)
        self.assertNotEqual(sid,self.collector.sid)
        self.frames(2,self.publish)
        self.assertFalse(self.frames(2,self.consume)['execution_authorized'])
