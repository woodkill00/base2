"""Base2 synthetic platform adapters. No installed services or runtime readers."""
from contextlib import closing
from copy import deepcopy
from hashlib import sha256
import os
from pathlib import Path
import socket
import sqlite3
import ssl
import subprocess
from types import SimpleNamespace
import json
from unittest.mock import Mock

import yaml
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from preview_health_attestation import PURPOSES
from preview_health_engine import Engine
from preview_health_executor import Executor, actions, install_executor, completion_check, ACTIONS
from preview_health_manager import Manager
from preview_health_service import load_authority, peer_frames
from preview_health_watch import Watch, install_watch
from project_preview_contract import canonical, digest, Refused
from scripts.python.pi_preview_manager import bind_dispatch, CompletionMirror, pending_reader
from scripts.python.pi_preview_registration import Rejected


def private(root, name, data):
    with os.fdopen(os.open(root/name,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o400),'wb') as stream:
        stream.write(data)


class Platform:
    def prepare_platform(self):
        self.keys = {k:Ed25519PrivateKey.generate() for k in PURPOSES}
        public = {k:v.public_key().public_bytes_raw() for k,v in self.keys.items()}
        self.authority_scope = digest(self.policy().scope)
        self.high = {k:digest([k,self.owner.case.anchor.head()]) for k in PURPOSES}
        private(self.base,'verifiers',canonical({k:v.hex() for k,v in public.items()}))
        private(self.base,'authority',canonical(dict(scope=self.authority_scope,
            pins={k:sha256(v).hexdigest() for k,v in public.items()})))
        self.authority = load_authority(self.base,self.authority_scope,lambda:self.now,self.high.__getitem__)
        self.journal = lambda:sqlite3.connect(self.base/'journal.db')
        with closing(self.journal()) as db:
            install_watch(db)
        self.watch = Watch(self.journal,self.authority,self.stamp['versions'])
        self.baseline()
        self.identities = {}
        for role in ('collector','source'):
            key,leaf = self.base/(role+'.key'),self.base/(role+'.crt')
            name = role+'.example.invalid'
            subprocess.run(['openssl','req','-x509','-newkey','ec','-pkeyopt','ec_paramgen_curve:P-256',
                '-nodes','-days','1','-subj','/CN='+name,'-addext','subjectAltName=DNS:'+name,
                '-keyout',str(key),'-out',str(leaf)],capture_output=True,check=True,timeout=8)
            self.identities[role] = key.read_bytes(),leaf.read_bytes()
        self.pins = [sha256(ssl.PEM_cert_to_DER_cert(self.identities[k][1].decode())).hexdigest()
                     for k in ('collector','source')]

    def sign(self,purpose,subject):
        statement = dict(version=1,purpose=purpose,scope=self.authority_scope,
                         subject=digest(subject),head=self.high[purpose],issued=self.now,until=self.now+30)
        return dict(statement=statement,signature=self.keys[purpose].sign(canonical(statement)).hex())

    def baseline(self):
        self.watch.reconcile(self.stamp,self.sign('journal',['reconcile',self.stamp]))

    def open_wire(self):
        roots = {}
        for role,other in [('collector','source'),('source','collector')]:
            root = self.arguments(role)[0]
            private(root,'key',self.identities[role][0])
            private(root,'leaf',self.identities[role][1])
            private(root,'issuer',self.identities[other][1])
            roots[role] = root
        a,b = socket.socketpair()
        server = self.pool.submit(peer_frames,b,roots['source'],'source')
        self.client = peer_frames(a,roots['collector'],'collector')
        self.addCleanup(self.client.close)
        self.server = server.result(timeout=5)
        self.addCleanup(self.server.close)

    def engine(self):
        p = self.providers
        h = self.host
        proxy = {kind:{name+'@file':dict(v,status='enabled') for name,v in entries.items()}
                 for kind,entries in h.http.items()}
        proxy.update(errors=[],reload=h.witness)
        network = deepcopy(self.network)
        docs, pins = {}, {}
        overlay = yaml.safe_load(Path('specs/121-pi-preview-client/packaging/managed.compose.yml').read_text())
        for key, role in zip(self.readers.serving,('react-app','api'),strict=True):
            doc = json.loads(self.readers.inspect(key,0))
            member = network['Containers'][key]
            address = member['IPAddress']
            nets = {'app_network':dict(NetworkID=network['Id'],EndpointID=key,
                                       IPAddress=address,Aliases=member['Aliases'])}
            doc['NetworkSettings'] = dict(Networks=nets)
            doc['Config']['ExposedPorts'] = {str(port)+'/tcp':{} for port in member['Ports']}
            doc['HostConfig']['RestartPolicy'] = dict(Name=overlay['services'][role]['restart'])
            pins[key] = digest([doc['HostConfig'],doc['Config'],doc['Mounts'],nets])
            network['Containers'][key] = dict(IPv4Address=address+'/16',EndpointID=key)
            docs[key] = doc
        blobs = {sha256(raw).hexdigest():raw for pair in self.owner.fixture.packet['images'].values()
                 for raw in pair.values()}
        native = SimpleNamespace(traefik=lambda _:canonical(proxy),network=lambda _:canonical(network),
            container=lambda key,_:canonical(docs[key]),content=lambda key,_:blobs[key])
        self.inspected = docs
        return Engine(native,self.readers.serving,network['Id'],p.platforms,pins,self.witness)

    def test_signed_dispatch(self):
        dispatch = lambda:sqlite3.connect(self.base/'dispatch.db')
        with closing(dispatch()) as db:
            install_executor(db)
        mirror_db = sqlite3.connect(self.base/'mirror.db')
        self.addCleanup(mirror_db.close)
        CompletionMirror.install(mirror_db)
        mirror = CompletionMirror(mirror_db)
        lock = self.base/'executor.lock'
        lock.touch(mode=0o600)
        recipes = SimpleNamespace(**{name:Mock(return_value=None) for name in ACTIONS})
        pins = {name:digest(['fixed',name]) for name in ACTIONS}
        def link(deadline):
            client,server = socket.socketpair(socket.AF_UNIX,socket.SOCK_SEQPACKET)
            self.dispatch_result = self.pool.submit(worker.serve,server)
            return client
        release = self.owner.binding['artifact_digest']
        permits = {}
        pending = pending_reader(self.connect,self.authority_scope,release,permits.__getitem__)
        with self.assertRaisesRegex(Rejected,'NO_CURRENT_DISPATCH'):
            pending()
        manager,worker = bind_dispatch(Manager,Executor,actions,completion_check,
            scope=self.authority_scope,authority=self.authority,manager_db=self.connect,
            dispatch_db=dispatch,authorize=lambda db,s,k,g,a:a==digest([s,k,g]),
            bootstrap=lambda *_:False,pending=pending,recipes=recipes,pins=pins,
            manager_uid=os.getuid(),executor_uid=os.getuid(),channel=link,confirmed=mirror.confirmed,
            manager_lock=self.base/'manager.lock',executor_lock=lock,
            deployment_lock_path=self.base/'deployment.lock',marker=self.base/'managed')
        for kind in ('deploy','reload','restart','teardown'):
            approval = digest([self.authority_scope,kind,self.generation])
            ticket = digest([self.authority_scope,kind,self.generation,approval])
            permit = dict(kind=kind,previous=self.generation,approval=approval,
                          recipe=pins[kind],release=self.owner.binding['artifact_digest'])
            signature = self.sign('execution',[ticket,permit])
            permits[ticket] = permit,signature
            self.assertEqual(manager.change(kind,self.generation,approval),ticket)
            self.assertEqual(self.dispatch_result.result(timeout=4),ticket)
            for field in ('approval','previous','release','kind'):
                permits[ticket] = dict(permit,**{field:digest('wrong')}),signature
                with self.assertRaisesRegex(Rejected,'DISPATCH_BINDING'):
                    pending()
            permits[ticket] = permit,signature
            getattr(recipes,kind).assert_called_once_with()
            generation, receipt = digest(['next',ticket]),digest(['finished',ticket])
            if kind != 'teardown':
                with self.assertRaisesRegex(Rejected,'COMPLETION_MISSING'):
                    manager.reconcile(ticket,generation,receipt)
            subject = [ticket,digest(permit),kind,generation,receipt]
            with self.assertRaisesRegex(Refused,'ATTEST_BINDING'):
                worker.complete(ticket,generation,receipt,self.sign('execution',subject))
            proof = self.sign('completion',subject)
            worker.complete(ticket,generation,receipt,proof)
            with closing(dispatch()) as db:
                mirror.record(db,ticket,generation,receipt,proof,self.authority)
            if kind == 'teardown':
                with self.assertRaisesRegex(Refused,'MANAGER_PENDING'):
                    manager.reconcile(ticket,generation,receipt)
            else:
                manager.reconcile(ticket,generation,receipt)
                self.generation = generation
                with self.assertRaisesRegex(Rejected,'NO_CURRENT_DISPATCH'):
                    pending()

    def test_watch_fences(self):
        for kind,code in [('reload','WATCH_MUTATION'),('replace','WATCH_MUTATION'),
                          ('restart','WATCH_MUTATION'),('gap','WATCH_GAP'),('loss','WATCH_GAP'),
                          ('disconnect','WATCH_DISCONNECTED')]:
            event = dict(epoch=self.stamp['epoch'],cursor=self.stamp['cursor']+1,
                         floor=1,kind=kind,stamp=digest(self.stamp))
            if kind=='gap':
                event['cursor'] += 1
            if kind=='loss':
                event['floor'] = event['cursor']+1
            def receive(deadline):
                if kind=='disconnect':
                    raise EOFError
                return event,self.sign('journal',['event',event])
            with self.assertRaisesRegex(Refused,code):
                self.watch.step(receive)
            with self.assertRaisesRegex(Refused,'WATCH_BLOCKED'):
                self.watch.witness()
            self.stamp['epoch'] = digest(kind)
            self.baseline()
            self.assertEqual(self.watch.witness(),self.stamp)

    def test_shared_builder_key_refused(self):
        from scripts.python.pi_preview_build_statement import verify_registered_builds
        fixture = self.owner.fixture
        keys = dict(fixture.trusted_keys)
        keys['api'] = keys['frontend'][0],keys['api'][1]
        with self.assertRaisesRegex(ValueError,'preview evidence rejected'):
            verify_registered_builds(self.owner.case.plan,fixture.policies,fixture.bundles,
                                     keys,fixture.check_current)
