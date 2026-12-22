"""Base2 synthetic platform adapters. No installed services or runtime readers."""
from contextlib import closing
import time
from concurrent.futures import ThreadPoolExecutor
from preview_health_local_reads import LocalReads
from preview_health_loop import serve_manager, serve_executor, serve_journal
from preview_health_records import Feed
from preview_health_exchange import (Exchange, permit_provider, permit_client, CompletionSigner,
                                     install_decisions, apply_completion, fetch_mirror)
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
from scripts.python.pi_preview_manager import bind_dispatch, CompletionMirror, pending_reader, fixed_recipes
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
        def http(routes):
            def respond(sock):
                with sock:
                    sock.settimeout(2)
                    request = sock.makefile('rb')
                    with request:
                        path = request.readline(512).split()[1].decode()
                        while request.readline(512) not in (b'',b'\r\n'):
                            pass
                    data = routes[path]()
                    sock.sendall(b'HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n'%len(data)+data)
            def connect(deadline):
                a,b = socket.socketpair()
                self.pool.submit(respond,b)
                return a
            return connect,os.getuid()
        docker = {'/containers/'+k+'/json':lambda k=k:canonical(docs[k]) for k in docs}
        docker['/networks/'+network['Id']] = lambda:canonical(network)
        manifests = {doc['ImageManifestDescriptor']['digest'][7:] for doc in docs.values()}
        self.blobs = blobs
        native = LocalReads(http(docker),http({'/blobs/sha256:'+k:lambda k=k:blobs[k] for k in blobs}),
            http({'/effective/file':lambda:canonical(proxy)}),network['Id'],docs,manifests,self.witness)
        self.inspected = docs
        return Engine(native,self.readers.serving,network['Id'],p.platforms,pins,self.witness)

    def test_bad_manifest_stops_config(self):
        reads = self.readers.native
        reads.configs.clear()
        key = next(iter(reads.manifests))
        self.blobs[key] += b' '
        with self.assertRaisesRegex(Refused,'READ_DIGEST'):
            reads.content(key,time.monotonic()+2)
        with self.assertRaisesRegex(Refused,'READ_IMAGE'):
            reads.content(next(iter(self.blobs.keys()-reads.manifests)),time.monotonic()+2)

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
        uid = os.getuid()
        pool = ThreadPoolExecutor(max_workers=6)
        self.addCleanup(pool.shutdown)
        decisions = lambda:sqlite3.connect(self.base/'signer.db')
        with closing(decisions()) as db:
            install_decisions(db)
        def endpoint(protocol,provider):
            def read():
                client,server = socket.socketpair(socket.AF_UNIX,socket.SOCK_SEQPACKET)
                result = pool.submit(protocol.serve,server,uid,provider)
                fetch = protocol.read if isinstance(protocol,Feed) else protocol.fetch
                try:
                    return fetch(lambda _:client,uid)
                finally:
                    result.result(timeout=4)
            return read
        def feed(view,db):
            return endpoint(Feed(self.scope,view),db)
        def exchange(purpose,provider):
            return endpoint(Exchange(self.scope,purpose),provider)
        current = feed('pending',self.connect)
        committed = feed('committed',dispatch)
        reserved = feed('reserved',dispatch)
        def signer():
            return CompletionSigner(decisions,self.authority,current,reserved,committed,
                lambda:(generation,receipt),lambda observed:exited and observed==tuple(subject),self.sign)
        def link(deadline):
            client,server = socket.socketpair(socket.AF_UNIX,socket.SOCK_SEQPACKET)
            self.dispatch_result = pool.submit(serve_executor,worker,lambda _:server,lambda:False)
            return client
        release = self.owner.binding['artifact_digest']
        permits = {}
        pending = pending_reader(self.connect,self.authority_scope,release,permits.__getitem__)
        with self.assertRaisesRegex(Rejected,'NO_CURRENT_DISPATCH'):
            pending()
        def lookup(ticket):
            return pending()
        remote = permit_client(exchange('permit',permit_provider(self.scope,current,lookup)))
        measured = {k:(release,v) for k,v in pins.items()}
        with self.assertRaisesRegex(Rejected,'RECIPE_INVALID'):
            fixed_recipes(recipes,dict(pins,restart=pins['deploy']),release,measured.__getitem__)
        handlers = fixed_recipes(recipes,pins,release,measured.__getitem__)
        measured['deploy'] = (release,digest('tampered'))
        with self.assertRaisesRegex(Rejected,'RECIPE_CHANGED'):
            handlers.deploy()
        recipes.deploy.assert_not_called()
        measured['deploy'] = (release,pins['deploy'])
        manager,worker = bind_dispatch(Manager,Executor,actions,completion_check,
            scope=self.authority_scope,authority=self.authority,manager_db=self.connect,
            dispatch_db=dispatch,authorize=lambda db,s,k,g,a:a==digest([s,k,g]),
            bootstrap=lambda *_:False,pending=remote,recipes=handlers,pins=pins,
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
            request = dict(operation=kind,expected=self.generation,approval=approval)
            if kind=='restart':
                recipes.restart.side_effect = InterruptedError
            self.assertEqual(serve_manager(manager,lambda _:request,lambda:False),[ticket])
            if kind=='restart':
                with self.assertRaisesRegex(Refused,'EXEC_UNCERTAIN'):
                    self.dispatch_result.result(timeout=4)
            else:
                self.assertEqual(self.dispatch_result.result(timeout=4),1)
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
            exited = False
            with self.assertRaisesRegex(Refused,'RECORD_UNVERIFIED'):
                signer().completion()
            exited = True
            # Drop first signed response, reconstruct the signer on its durable ledger.
            lost = exchange('completion',signer().completion)()
            original = receipt
            receipt = digest(['conflict',ticket])
            subject[-1] = receipt
            with self.assertRaisesRegex(Refused,'SIGN_CONFLICT'):
                signer().completion()
            receipt = subject[-1] = original
            apply_completion(worker,exchange('completion',signer().completion))
            with self.assertRaisesRegex(Refused,'EXEC_UNKNOWN'):
                apply_completion(worker,lambda:lost)
            key,confirmed = fetch_mirror(committed,self.authority,exchange('mirror',signer().mirror))
            mirror.record(confirmed,*key)
            getattr(recipes,kind).assert_called_once_with()
            if kind == 'teardown':
                with self.assertRaisesRegex(Refused,'MANAGER_PENDING'):
                    manager.reconcile(ticket,generation,receipt)
            else:
                reconcile = dict(operation='reconcile',ticket=ticket,generation=generation,receipt=receipt)
                self.assertEqual(serve_manager(manager,lambda _:reconcile,lambda:False),[ticket])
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
                                     keys,fixture.check_current,**self.build_checks)

    def test_journal_service(self):
        self.stamp['epoch'] = digest('independent')
        event = dict(epoch=self.stamp['epoch'],cursor=self.stamp['cursor']+1,
                     floor=1,kind='heartbeat',stamp=digest(self.stamp))
        packet = event,self.sign('journal',['event',event])
        forwarded,cancelled = [],[]
        serve_journal(self.watch,self.stamp,self.sign('journal',['reconcile',self.stamp]),
            lambda _:packet,lambda value,_:forwarded.append(value),cancelled.append,lambda:bool(forwarded))
        self.assertEqual(forwarded,[packet])
        self.assertEqual(cancelled,['WATCH_STOPPED'])

    def test_changed_builder_pin(self):
        from scripts.python.pi_preview_build_statement import verify_registered_builds
        fixture = self.owner.fixture
        for role in ('frontend','api'):
            policies = deepcopy(fixture.policies)
            policies[role]['key_digest'] = digest('superseded')
            with self.assertRaisesRegex(ValueError,'preview evidence rejected'):
                verify_registered_builds(self.owner.case.plan,policies,fixture.bundles,
                                         fixture.trusted_keys,fixture.check_current,**self.build_checks)
