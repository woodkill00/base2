"""Disposable source manager, pinned inventory IPC and isolated HTTPS worker."""
from contextlib import closing
from preview_health_service import recovery_session
from preview_health_records import recovery_attestor
from preview_health_watch import install_watch
from preview_health_loop import exporter, SessionLoop, reconcile_session
from pi_preview_platform import Platform
from scripts.python.pi_preview_trial import Trial
from scripts.python.pi_preview_registration import Rejected
from hashlib import sha256
import fcntl
import json
import mmap
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch, Mock

import pi_preview_launch as launch
from preview_health_host import HostProviders
from preview_health_inventory import Inventory
from preview_health_ipc import InventoryClient, serve
from preview_health_manager import Manager, install_interlock, validate_schema
from preview_health_remote import native_capture
from preview_health_service import managed, source_session, collector_session
from preview_health_shared import SharedEvidence
from preview_health_worker import measure_isolated
from project_preview_contract import canonical, digest, Refused
from scripts.python.pi_preview_shared import collector_evidence
from scripts.python.pi_preview_manager import ManagedDeployment


class ManagedProfile(Platform, launch.LaunchFixture, unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        for role in ('source','collector'):
            directory = self.base/role
            directory.mkdir(mode=0o700)
            for suffix in ('.db','.lock'):
                (directory/(role+suffix)).touch(mode=0o600)
        self.source_path = self.base/'source/source.db'
        self.owner_path = self.base/'collector/collector.db'
        super().setUp()
        with closing(self.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            install_interlock(db)
            validate_schema(db,'source')
        with closing(self.owner.connect()) as db:
            validate_schema(db,'collector')
        self.executor = Mock()
        for kind in ('deploy','reload','restart','teardown'):
            getattr(self.executor,kind).return_value = None
        for name in ('manager.lock','deployment.lock','managed'):
            (self.base/name).touch(mode=0o600)
        self.scope = digest(self.policy().scope)
        self.prepare_platform()
        import sqlite3
        self.sessions = lambda:sqlite3.connect(self.base/'source-sessions.db')
        with closing(self.sessions()) as db:
            install_watch(db)
        self.manager = ManagedDeployment(Manager,self.connect,self.scope,
            lambda db,scope,kind,old,approval:approval==digest([scope,kind,old]),
            lambda db,scope,ticket,kind,old,new,proof:proof==digest([ticket,new]),
            self.executor,self.base/'manager.lock',self.base/'deployment.lock',self.base/'managed')
        self.generation = None
        self.advance('bootstrap')
        self.ipc_calls = 0

    def change(self,kind):
        return self.manager.change(kind,self.generation,digest([self.scope,kind,self.generation]))

    def advance(self,kind):
        ticket = self.change(kind)
        self.generation = digest([ticket,kind])
        self.manager.reconcile(ticket,self.generation,digest([ticket,self.generation]))

    def publish_files(self):
        self.readers = self.engine()
        receipts = {}
        p = self.providers
        pin = exporter(self.root,self.readers,p.expected,p.platforms,p.resolve_auth,p.environment,
                       lambda:self.stamp,lambda k,r:receipts.update({k:r}))
        receipt = receipts[self.witness()]
        self.assertEqual(pin,digest(receipt))
        return receipt

    def test_automatic_restart_refused(self):
        self.readers.docs.clear()
        first = next(iter(self.inspected.values()))
        first['HostConfig']['RestartPolicy']['Name'] = 'unless-stopped'
        with self.assertRaisesRegex(Refused,'ENGINE_LAUNCH'):
            self.readers.network(time.monotonic()+2)

    def test_manager(self):
        def deploy(ticket):
            with (self.base/'deployment.lock').open('a') as lock:
                with self.assertRaises(BlockingIOError):
                    fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            with self.assertRaises(BlockingIOError):
                self.change('restart')
        self.executor.deploy.side_effect = deploy
        self.advance('deploy')
        self.advance('reload')
        self.executor.restart.side_effect = InterruptedError
        with self.assertRaises(InterruptedError):
            self.change('restart')
        with self.assertRaisesRegex(Refused,'MANAGER_GENERATION'):
            self.change('restart')
        ticket = self.executor.restart.call_args.args[0]
        fresh = digest('reconciled')
        with self.assertRaisesRegex(Refused,'MANAGER_PROOF'):
            self.manager.reconcile(ticket,fresh,digest('wrong'))
        self.manager.reconcile(ticket,fresh,digest([ticket,fresh]))
        self.generation = fresh
        self.executor.restart.assert_called_once()
        terminal = self.change('teardown')
        with self.assertRaisesRegex(Refused,'MANAGER_PENDING'):
            self.manager.reconcile(terminal,digest('new'),digest('proof'))
        with self.assertRaisesRegex(Refused,'MANAGER_GENERATION'):
            self.change('deploy')
        with self.assertRaisesRegex(Refused,'SERVICE_GENERATION'):
            with managed('source',*self.arguments('source')) as service:
                with service:
                    pass

    def test_direct_bootstrap_refuses_managed_host(self):
        recipe = Path('digital_ocean/scripts/bash/full-preview-remote.sh').read_text()
        gate = recipe[recipe.index('if [[ ! /proc/self/fd/9'):recipe.index('repo_root=')]
        gate = gate.replace('/run/base2-preview-mutation.lock',str(self.base/'deployment.lock'))
        gate = gate.replace('/etc/preview-evidence/managed',str(self.base/'managed'))
        result = subprocess.run(['bash','-c','set -eu; fail_stage() { exit 75; }\n'+gate],timeout=3)
        self.assertEqual(result.returncode,75)
        (self.base/'managed').unlink()
        with self.assertRaises(FileNotFoundError):
            self.change('deploy')
        self.executor.deploy.assert_not_called()

    def collect(self,request):
        with self.assertRaisesRegex(Refused,'MANAGER_BUSY'):
            self.change('deploy')
        self.executor.deploy.assert_not_called()
        futures = []
        def connect(deadline):
            self.assertGreater(deadline,time.monotonic())
            client,server = socket.socketpair(socket.AF_UNIX,socket.SOCK_SEQPACKET)
            futures.append(self.pool.submit(serve,server,os.getuid(),self.scope,self.root,
                os.getuid(),self.manifest,self.approval,self.witness))
            self.ipc_calls += 1
            return client
        ipc = InventoryClient(connect,os.getuid(),self.scope,self.manifest,self.approval,self.witness)
        p = self.providers
        provider = HostProviders(ipc.read,ipc.blob,p.expected,p.resolve_auth,p.environment,p.platforms)
        reader = Inventory(provider.routing,provider.network,provider.instances,provider.images,p.resolve_auth)
        try:
            return native_capture(request,reader,self.roles,self.policies,self.watch.witness,lambda:self.now)
        finally:
            for future in futures:
                future.result(timeout=3)

    def job(self):
        return dict(expected=self.owner.binding,producer=self.owner.actor,sequence=self.source_anchor+1,target=self.target,
                    root=self.tls.root,profile='test-ca',ca_pin=self.tls.hash,uid=os.getuid())

    def isolated(self):
        # Substitute only the worker's outbound dialer. Run the pinned worker as __main__.
        run = subprocess.run
        packet = dict(root=str(self.tls.root),target=self.target,binding=self.owner.binding,
                      manifest=self.owner.case.plan['manifest'],ready=self.ready)
        def invoke(args,**kwargs):
            self.assertEqual(args[1:4],['-I','-S','-B'])
            self.assertEqual(Path(args[-1]).name,'preview_health_worker.py')
            wrapper = ('import runpy,sys,os;sys.path[:0]=[os.path.dirname(sys.argv[1]),sys.argv.pop(3)];'
                       'runpy.run_path(sys.argv.pop(3),run_name="__main__")')
            helper = Path(__file__).with_name('measure_fixture.py')
            result = run(args[:-1]+['-c',wrapper,args[-1],json.dumps(packet),str(Path.cwd()),str(helper)],**kwargs)
            self.now = int(time.time())
            self.last_outcome = json.loads(result.stdout).get('outcome')
            return result
        return patch('subprocess.run',invoke)

    def test_large_parent(self):
        with mmap.mmap(-1,160*1024**2), self.isolated():
            for ready, outcome in ((True,'healthy'),(False,'unhealthy')):
                self.ready['api'] = ready
                result = self.pool.submit(measure_isolated,approved_pin=self.pin,**self.job()).result(timeout=7)
                self.assertEqual(result['outcome'],outcome)

    def arguments(self,role,sid=None):
        template = super().launch(role,sid)
        other = 'source' if role=='collector' else 'collector'
        template.config['issuer_pin'] = sha256(self.identities[other][1]).hexdigest()
        directory = self.base/role
        creds = Path(tempfile.mkdtemp(dir=self.base))
        anchor = digest(self.source_anchor if role=='source' else self.anchor)
        pins = dict(role=role,config_digest=digest(template.config),generation=self.generation,
                    anchor=anchor,measurement=self.pin if role=='source' else None)
        for name,value in [('config',template.config),('approval',pins)]:
            with os.fdopen(os.open(creds/name,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o400),'wb') as file:
                file.write(canonical(value))
        signed = self.sign('witness',[role,anchor,anchor])
        def witness(db,who,pin):
            self.authority.witness(signed,lambda db,who:digest(
                db.execute('SELECT count(*) FROM source_seen').fetchone()[0] if who=='source' else self.anchor
            ))(db,who,pin)
            self.assertEqual(pin,anchor)
            return template.verify_witness(db,who)
        def startup(db,who,approved):
            self.assertEqual(approved,pins)
            return template.verify_startup(db,who)
        return creds,directory,self.policy(),template.dependencies,witness,startup,template.audit

    def session(self,lose=False,capture=None):
        self.now = int(time.time())
        self.open_wire()
        o = self.owner
        b = o.broker
        request = b.store.issue(b.peer,self.now)
        if lose:
            send = self.server.send
            def interrupt(reply,deadline):
                if self.committed():
                    self.server.close()
                    raise Refused('WIRE_DISCONNECTED')
                send(reply,deadline)
            self.server.send = interrupt
        def bind(c):
            self.c = c
            owner = collector_evidence(c,o.callbacks,SharedEvidence,lambda:self.now,o.audit)
            if capture:
                verify = owner.verify_pair
                def checked(db,receipt,sample):
                    until = verify(db,receipt,sample)
                    capture(sample)
                    return until
                owner.verify_pair = checked
            owner.recover()
            return owner
        src,dst = self.arguments('source'),self.arguments('collector')
        counter = self.stamp['cursor']
        def receive(deadline):
            nonlocal counter
            time.sleep(0.02)
            counter += 1
            event = dict(epoch=self.stamp['epoch'],cursor=counter,floor=1,
                         kind='heartbeat',stamp=digest(self.stamp))
            return event,self.sign('journal',['event',event])
        def invalidate(code):
            raise OSError('owner unavailable')
        self.loop = SessionLoop(self.sessions,self.authority,self.stamp['versions'],invalidate)
        with self.isolated():
            future = self.pool.submit(self.loop.run,self.server,self.stamp,
                self.sign('journal',['reconcile',self.stamp]),receive,
                lambda wire,witness:source_session(wire,*src,self.collect,witness,self.job),lambda:False)
            try:
                return collector_session(self.client,*dst,admission=b.store,peer=b.peer,producer=o.actor,
                    request=request,accept=lambda r,raw:b.store.accept(b.peer,r,raw,self.now,reconciliation='fixture'),
                    bind=bind)
            finally:
                future.result(timeout=10)

    def trial(self):
        return Trial(self.owner.connect,self.owner.callbacks,self.policy().scope['registration_head'],
                     self.owner.binding,lambda:self.now)

    def trial_session(self,end,capture):
        self.assertGreater(end,time.monotonic())
        return self.session(capture=capture),self.c.sid

    def test_trial(self):
        trial = self.trial()
        self.assertTrue(trial.run(self.trial_session,seconds=12)['accepted'])
        with self.assertRaisesRegex(Rejected,'TRIAL_LIMIT'):
            trial.run(self.trial_session)

    def test_trial_unhealthy(self):
        self.ready['api'] = False
        with self.assertRaisesRegex(Rejected,'TRIAL_OBSERVATION'):
            self.trial().run(self.trial_session)

    def test_trial_wrong_head(self):
        runner = self.trial()
        runner.head = digest('replacement')
        with self.assertRaisesRegex(Rejected,'TRIAL_SCOPE'):
            runner.run(self.trial_session)
        self.assertEqual(self.ipc_calls,0)

    def test_trial_expired(self):
        def late(end,capture):
            result = self.trial_session(end,capture)
            self.now += 31
            return result
        with self.assertRaisesRegex(Rejected,'TRIAL_EXPIRED'):
            self.trial().run(late)

    def test_trial_wrong_session(self):
        def unrelated(end,capture):
            result,_ = self.trial_session(end,capture)
            return result,digest('other')
        with self.assertRaisesRegex(Rejected,'TRIAL_RECEIPT'):
            self.trial().run(unrelated)

    def test_managed(self):
        self.assertFalse(self.session()['execution_authorized'])
        self.assertEqual(self.last_outcome,'healthy')
        self.assertEqual(self.ipc_calls,len(self.manifest['pins']))


    def test_recovery(self):
        with self.assertRaisesRegex(Refused,'WIRE_DISCONNECTED'):
            self.session(lose=True)
        self.assertTrue(self.loop.poisoned)
        restart = SessionLoop(self.sessions,self.authority,self.stamp['versions'],Mock())
        with self.assertRaisesRegex(Refused,'LOOP_RECOVERY_REQUIRED'):
            restart.run(Mock(),self.stamp,None,None,None,lambda:False)
        with closing(self.sessions()) as db:
            serial,nonce = db.execute("SELECT seq,stamp FROM watch_log WHERE reason='SESSION_BEGIN'").fetchone()
        sid = self.c.sid
        with closing(self.owner.connect()) as db:
            state, seq = db.execute('SELECT state,owner_seq FROM collector_flow WHERE sid=?',(sid,)).fetchone()
            self.assertEqual(state,'PUBLISH-committed')
        with closing(self.connect()) as db:
            epoch, step, last = db.execute('SELECT epoch,step,last FROM source_flow WHERE sid=?',(sid,)).fetchone()
        self.assertEqual(step,2)
        self.source_anchor = 1
        self.record_owner_anchor()
        for role in ('source','collector'):
            with self.assertRaisesRegex(Refused,'SUPERVISOR_RECOVERY_REQUIRED'):
                with self.launch(role):
                    pass
        self.open_wire()
        def attest(q,result):
            self.assertEqual(result['owner_sequence'],seq)
            self.assertEqual(result['previous'],state)
            with closing(self.owner.connect()) as db:
                self.assertEqual(db.execute('SELECT code FROM preview_events WHERE seq=?',(seq,)).fetchone(),('PUBLISH',))
                mark, code = db.execute('SELECT seq,code FROM preview_events ORDER BY seq DESC LIMIT 1').fetchone()
                self.assertEqual(code,'FLOW_INVALIDATED')
                self.assertEqual(db.execute('SELECT state FROM collector_flow WHERE sid=?',(sid,)).fetchone(),('invalidated',))
            self.assertGreater(mark,seq)
            self.assertEqual((q['sid'],q['source_epoch'],q['step'],q['last'],q['binding']),
                             (sid,epoch,step,last,self.policy().binding))
            self.assertEqual(result['invalidation_sequence'],mark)
            self.watermark = mark
            issue = recovery_attestor(self.owner.connect,self.sign)
            with self.assertRaisesRegex(Refused,'RECOVERY_WATERMARK'):
                issue(q,dict(result,invalidation_sequence=seq))
            return issue(q,result)
        def recover(role,wire,**kwargs):
            creds,state,policy,checks,witness,startup,audit = self.arguments(role,sid)
            anchor = digest(self.source_anchor if role=='source' else self.anchor)
            def head(db,who):
                witness(db,who,anchor)
                return anchor
            packet = self.sign('witness',[role,anchor,anchor])
            recovery_session(wire,role,creds,state,policy,checks,self.authority,packet,
                head,startup,audit,sid,lambda r,k,b:(r,k,b)==(role,sid,policy.binding),**kwargs)
        future = self.pool.submit(recover,'source',self.server)
        b = self.owner.broker
        recover('collector',self.client,attest=attest,admission=b.store,peer=b.peer,producer=self.owner.actor)
        future.result(timeout=7)
        proof = self.sign('recovery',['session-drained-v1',serial,nonce,self.watermark])
        with self.assertRaisesRegex(Refused,'ATTEST_BINDING'):
            reconcile_session(self.sessions,self.authority,seq,proof)
        reconcile_session(self.sessions,self.authority,self.watermark,proof)
        self.record_owner_anchor()
        self.stamp.update(epoch=digest('new'),expires_at=self.now+20)
        self.baseline()
        self.export_generation()
        self.assertFalse(self.session()['execution_authorized'])
        self.assertEqual(self.last_outcome,'healthy')
        self.assertNotEqual(self.c.sid,sid)
