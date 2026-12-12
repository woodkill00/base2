"""Base2-owned launch and recovery against disposable, isolated TLS peers."""
from contextlib import closing
from copy import deepcopy
from hashlib import sha256
import fcntl
import os
from pathlib import Path
import subprocess
import time
from types import SimpleNamespace
import unittest

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from pi_preview_supervised import SupervisedFixture
from preview_health_broker import publish
from preview_health_launch import Launch, Recovery
from preview_health_shared import SharedEvidence
from project_preview_contract import canonical, digest, Refused
from scripts.python.pi_preview_shared import supervised_evidence
import test_preview_health_producer as producer
import test_preview_health_adapters as adapters


class LaunchFixture(SupervisedFixture):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        class MeasurementTLS(producer.PrivateTLSTests):
            pass
        MeasurementTLS.setUpClass()
        cls.addClassCleanup(MeasurementTLS.doClassCleanups)
        cls.tls = MeasurementTLS

    def setUp(self):
        super().setUp()
        self.now = int(time.time())
        self.stamp['expires_at'] = self.now+25
        self.export_generation()
        self.target = dict(adapters.target(),lease_expires_at=self.now+30)
        self.pin = digest([self.owner.binding,self.owner.actor,self.target,'test-ca',self.tls.hash])
        self.ready = {'frontend':True,'api':True}
        self.valid = True

    def export_generation(self):
        h, p = self.host,self.providers
        h.witness = h.expected['witness'] = self.witness()
        rows = deepcopy(h.rows)
        network = {r['Id']:{k:v for k,v in r.items() if k not in ('Id','NetworkID')}
                   for r in rows['network']}
        docs = {}
        for row in deepcopy(rows['instances']):
            row['ImageManifestDescriptor'] = dict(digest='sha256:'+row.pop('Manifest'))
            row['Image'] = 'sha256:'+row['Image']
            row['Config'].update(Env=['synthetic-redaction'],Labels={'fixture':'private'})
            docs[row['Id']] = row
        effective = dict(providers=['file'],errors=[],http=h.http,applied=True,reload=h.witness)
        self.network = dict(Id=rows['network'][0]['NetworkID'],Containers=network)
        self.readers = SimpleNamespace(serving=tuple(docs),effective=lambda _:canonical(effective),
            network=lambda _:canonical(self.network),inspect=lambda key,_:canonical(docs[key]),
            manifest=lambda key,_:p.blob(key,'manifest'),config=lambda key,_:p.blob(key,'config'))
        self.manifest = self.publish_files()
        expected = {'routing-0.json':h.read('routing',0)}
        for kind, items in rows.items():
            expected[kind+'-0.json'] = canonical(dict(index=0,terminal=True,witness=h.witness,items=items))
        for key, blobs in self.owner.fixture.packet['images'].items():
            for kind, raw in blobs.items():
                expected[key+'.'+kind] = raw
        pins = {k:sha256(v).hexdigest() for k,v in expected.items()}
        self.assertEqual(self.manifest['pins'],pins)
        self.approval = digest(dict(version=1,witness=h.witness,pins=pins,nonce=self.manifest['nonce']))

    def publish_files(self):
        p = self.providers
        return publish(self.root,self.readers,p.expected,p.platforms,p.resolve_auth,p.environment,self.witness)

    def measurement(self):
        import json
        import sys
        packet = dict(target=self.target, binding=self.owner.binding, actor=self.owner.actor,
                      manifest=self.owner.case.plan['manifest'], ready=self.ready,
                      pin=self.pin, root=str(self.tls.root), ca=self.tls.hash, now=self.now)
        result = subprocess.run([sys.executable,'-B',str(Path(__file__).with_name('measure_fixture.py'))],
                                input=canonical(packet),capture_output=True,timeout=8,check=True)
        measured = json.loads(result.stdout)
        if 'refusal' in measured:
            raise Refused(measured['refusal'])
        self.last_outcome = measured['outcome']
        return measured

    def launch(self,role,sid=None):
        s = self.supervisor(role,sid)
        names = 'time audit identity inventory revocation ' + (
            'mutations journal measurement' if role=='source' else 'registration binding builds')
        dependencies = {name:lambda cfg:self.valid and cfg['inventory_pin']==self.approval
                        for name in names.split()}
        args = (role,s.config,s.fd,s.connect,self.policy(),s.verify_witness,s.verify_startup,s.audit)
        if sid:
            return Recovery(*args,dependencies=dependencies,sid=sid,
                authorize=lambda r,key,binding:(r,key,binding)==(role,sid,self.policy().binding))
        return Launch(*args,dependencies=dependencies)

    def session(self,lose=False):
        self.open_wire()
        o = self.owner
        b = o.broker
        src,dst = self.launch('source'),self.launch('collector')
        request = b.store.issue(b.peer,self.now)
        if lose:
            send = self.server.send
            def interrupt(reply,deadline):
                if src.endpoint and self.committed():
                    self.server.close()
                    raise Refused('WIRE_DISCONNECTED')
                send(reply,deadline)
            self.server.send = interrupt
        def bind(c):
            self.c = c
            service = supervised_evidence(dst,o.callbacks,SharedEvidence,lambda:self.now,o.audit)
            service.recover()
            return service
        future = self.pool.submit(src.source,self.server,collect=self.collect,
            witness=lambda:deepcopy(self.stamp),measure=self.measurement)
        try:
            return dst.collector(self.client,admission=b.store,peer=b.peer,producer=o.actor,
                request=request,bind=bind,accept=lambda r,raw:b.store.accept(
                    b.peer,r,raw,self.now,reconciliation='fixture'))
        finally:
            future.result(timeout=9)

    def committed(self):
        with closing(self.owner.connect()) as db:
            return db.execute("SELECT 1 FROM collector_flow WHERE state='PUBLISH-committed'").fetchone()

    def recovery_pair(self, sid):
        return self.launch('source',sid),self.launch('collector',sid)


class InstalledProfile(LaunchFixture, unittest.TestCase):
    def test_complete(self):
        self.assertEqual(self.measurement()['outcome'],'healthy')
        self.assertFalse(self.session()['execution_authorized'])
        self.assertEqual(self.last_outcome,'healthy')

    def test_negative_readiness(self):
        for role in self.ready:
            self.ready[role] = False
            self.assertEqual(self.measurement()['outcome'],'unhealthy')
            self.ready[role] = True
        self.target['api_path'] = '/changed'
        with self.assertRaisesRegex(Refused,'MEASURE_SCOPE'):
            self.measurement()

    def test_inventory(self):
        self.readers.serving = tuple(reversed(self.readers.serving))
        with self.assertRaisesRegex(Refused,'HOST_INVENTORY_CHANGED'):
            self.publish_files()
        self.readers.serving = tuple(reversed(self.readers.serving))
        self.network['Containers'].pop(self.readers.serving[0])
        with self.assertRaisesRegex(Refused,'BROKER_INSTANCE'):
            self.publish_files()

    def test_launch_denied(self):
        self.valid = False
        with self.assertRaisesRegex(Refused,'LAUNCH_DEPENDENCY'):
            with self.launch('collector'):
                pass
        self.valid = True
        self.source_anchor += 1
        with self.assertRaisesRegex(Refused,'SUPERVISOR_ROLLBACK'):
            with self.launch('source'):
                pass

    def test_recipe_exclusion(self):
        script = Path('digital_ocean/scripts/bash/full-preview-remote.sh').read_text()
        block = script[script.index('if [[ ! /proc/self/fd/9'):script.index('repo_root=')]
        with self.subTest(mode='managed'):
            from tempfile import TemporaryDirectory
            with TemporaryDirectory() as root:
                block = block.replace('/run/base2-preview-mutation.lock',root+'/lock')
                block = block.replace('/etc/preview-evidence/managed',root+'/managed')
                command = ['bash','-c','set -eu; fail_stage() { exit 75; }\n'+block]
                subprocess.run(command,check=True)
                with Path(root,'lock').open('a') as held:
                    fcntl.flock(held,fcntl.LOCK_EX)
                    self.assertEqual(subprocess.run(command).returncode,75)
                Path(root,'managed').touch()
                self.assertEqual(subprocess.run(command).returncode,75)

    def test_recovery(self):
        with self.assertRaisesRegex(Refused,'WIRE_DISCONNECTED'):
            self.session(lose=True)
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
        source,collector = self.recovery_pair(sid)
        key = Ed25519PrivateKey.generate()
        public = key.public_key()
        def attest(q,result):
            self.assertEqual(result['owner_sequence'],seq)
            self.assertEqual(result['previous'],state)
            with closing(self.owner.connect()) as db:
                self.assertEqual(db.execute('SELECT code FROM preview_events WHERE seq=?',(seq,)).fetchone(),('PUBLISH',))
                mark, code = db.execute('SELECT seq,code FROM preview_events ORDER BY seq DESC LIMIT 1').fetchone()
                self.assertEqual(code,'FLOW_INVALIDATED')
                self.assertEqual(db.execute('SELECT state FROM collector_flow WHERE sid=?',(sid,)).fetchone(),('invalidated',))
            body = dict(challenge=q,publication=seq,watermark=mark)
            return dict(body=body,signature=key.sign(canonical(body)).hex())
        def verify(q,proof):
            body = proof['body']
            public.verify(bytes.fromhex(proof['signature']),canonical(body))
            self.assertEqual(body['challenge'],q)
            self.assertGreater(body['watermark'],body['publication'])
            self.assertEqual(q,dict(sid=sid,source_epoch=epoch,step=step,last=last,
                             binding=self.policy().binding,nonce=q['nonce'],recovery_epoch=source.endpoint.fence.epoch))
        future = self.pool.submit(source.recover,self.server,verify)
        b = self.owner.broker
        collector.recover(self.client,attest,admission=b.store,peer=b.peer,producer=self.owner.actor)
        future.result(timeout=7)
        self.record_owner_anchor()
        self.now += 3
        self.stamp.update(epoch=digest('new'),expires_at=self.now+20)
        self.export_generation()
        self.assertFalse(self.session()['execution_authorized'])
        self.assertEqual(self.last_outcome,'healthy')
        self.assertNotEqual(self.c.sid,sid)
