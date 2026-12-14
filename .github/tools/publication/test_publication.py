import io,json,sys,unittest,tempfile,subprocess,contextlib,shutil,hashlib
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parent))
import publication_supervisor as s
m=s.m
ID='AP-'+'a'*32
class Process:
    def __init__(self,rc=0,out=b'',err=b''):
        self.stdout=io.BytesIO(out);self.stderr=io.BytesIO(err);self.rc=rc
    def wait(self,timeout):
        if self.rc is None:raise subprocess.TimeoutExpired('fixture',timeout)
        return self.rc
    def kill(self):self.rc=-9
class Offline(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.root/'attempts').mkdir(mode=0o700)
        self.log=self.enterContext(contextlib.redirect_stderr(io.StringIO()))
        self.folder=self.root/'attempts'/ID
        self.calls=[]
        self.rows={q: (0,(v+'\n').encode()) for n,q,v in m.GATES if v}
        self.rows[m.PUSH]=(0,('*\t'+m.SHA+':'+m.REF+'\t[new branch]\n').encode())
        self.event=dict(id=919,head_sha=m.SHA,head_branch=m.BRANCH,repository=dict(full_name=m.REPO),
                        actor=dict(login=m.OWNER),path=m.FILE,event='push',run_attempt=1)
        self.before=(2,)
        self.after=(0,(m.SHA+'\t'+m.REF+'\n').encode())
        self.inner_save=m.write
    def spawn(self,q):
        self.calls.append(q)
        if q==m.LOOK:res=self.after if m.PUSH in self.calls else self.before
        elif q==m.RUN:res=(0,json.dumps(dict(total_count=1,workflow_runs=[self.event])).encode())
        else:res=self.rows[q]
        if res=='error':raise OSError(2,'SENSITIVE')
        return Process(*res)
    def start(self,args):
        self.assertEqual(args,s.argv(ID,False))
        self.assertEqual(self.get('before')['bridge'],'command-not-started')
        return Process(m.record(self.folder,ID,self.spawn,self.inner_save))
    def get(self,name='summary'):return json.loads((self.folder/(name+'.json')).read_text())
    def runit(self,start=None,save=m.write):return s.supervise(self.root,ID,start or self.start,save)
    def test_fixed_success(self):
        self.assertEqual(self.runit(),0)
        self.assertEqual(self.calls,[x[1] for x in m.GATES]+[m.PUSH,m.LOOK,m.RUN])
        self.assertEqual(self.get('inner')['run'],919)
        self.assertEqual(self.get()['push'],'invoked')
        self.assertEqual(m.PUSH[-1],m.SHA+':refs/heads/diag/media-339eb1c049e4-once')
        self.assertIn('--force-with-lease='+m.REF+':',m.PUSH)
    def test_launch_argv(self):
        a=s.host_argv('runner',ID,'a'*64)
        self.assertEqual(a[1:8],['--distribution','Ubuntu-24.04','--user','runner','--cd','/','--exec'])
        self.assertEqual(a[-4:],['/home/runner/.base2-publication/publication_supervisor.py','--approved-once',ID,'a'*64])
        for user in ('root','../bad','a b','user;echo'):
            with self.assertRaises(ValueError):s.host_argv(user,ID,'a'*64)
        for bad in ('main',ID+'\n',ID+'; echo','" && git push','refs/heads/other','../bad'):
            self.assertEqual(s.supervise(self.root,bad,self.start),64)
            with self.assertRaises(ValueError):s.argv(bad,False)
        self.assertEqual(self.calls,[])
    def test_disabled_real_local_child(self):
        tmp=self.root/'space & quotes test'
        tmp.mkdir()
        for p in ['publication_supervisor.py','publication_launcher.py']:shutil.copy(s.ROOT/p,tmp/p)
        for args,code in [(['refs/heads/other'],64),([],2)]:
            r=subprocess.run([sys.executable,'-IB',str(tmp/'publication_supervisor.py'),*args],capture_output=True,timeout=10)
            self.assertEqual(r.returncode,code)
        self.assertEqual(json.loads(r.stderr)['first']['reason'],'disabled')
        self.assertEqual(json.loads(r.stderr)['push'],'not-started')
    def test_replay(self):
        self.runit()
        self.assertEqual(self.runit(),73)
        with self.assertRaises(FileExistsError):m.record(self.folder,ID,self.spawn)
        self.assertEqual(self.calls.count(m.PUSH),1)
    def test_early_guards(self):
        for i,(name,q,v) in enumerate(m.GATES[:-1]):
            p=self.root/str(i)/ID;p.mkdir(parents=True)
            prev=self.rows[q];self.rows[q]=(0,b'wrong\n')
            self.assertEqual(m.record(p,ID,self.spawn),2)
            self.assertEqual(json.loads((p/'inner.json').read_text())['first']['stage'],name)
            self.rows[q]=prev
        self.assertNotIn(m.PUSH,self.calls)
    def test_absence_requires_exact_empty(self):
        for i,res in enumerate([(0,),(1,),(128,),(2,b'\n'),(2,b'',b'SENSITIVE')]):
            p=self.root/str(i)/ID;p.mkdir(parents=True)
            self.before=res
            self.assertNotEqual(m.record(p,ID,self.spawn),0)
        self.assertNotIn(m.PUSH,self.calls)
    def test_silent_bridge(self):
        self.assertEqual(self.runit(lambda a:Process(1)),1)
        self.assertEqual(self.get()['first'],dict(stage='bridge',reason='silent-exit',exit=1))
        self.assertEqual(self.get()['inner'],'missing-or-invalid')
        self.assertEqual(self.get()['push'],'unknown')
    def test_bridge_not_started(self):
        def bad(a):raise FileNotFoundError()
        self.assertEqual(self.runit(bad),2)
        self.assertIsNone(self.get()['bridgeExit'])
        self.assertEqual(self.get()['bridge'],'launch-error')
    def test_push_launch_failed(self):
        self.rows[m.PUSH]='error'
        self.assertEqual(self.runit(),2)
        self.assertEqual(self.get()['push'],'launch-error')
        self.assertIsNone(self.get()['first']['exit'])
    def test_silent_git(self):
        self.rows[m.PUSH]=(1,)
        self.assertEqual(self.runit(),1)
        self.assertEqual(self.get()['first'],dict(stage='push',reason='silent-exit',exit=1))
        self.assertEqual(self.get()['push'],'invoked')
    def test_remote_rejected(self):
        self.rows[m.PUSH]=(128,b'SENSITIVE',b'! [remote rejected] SENSITIVE')
        self.after=(2,)
        self.event['actor']={'login':'guest'}
        self.assertEqual(self.runit(),128)
        self.assertEqual(self.get()['first'],dict(stage='push',reason='remote-rejected',exit=128))
        self.assertEqual(self.calls[-2:],[m.LOOK,m.RUN])
        self.assertNotIn('SENSITIVE',self.log.getvalue()+str(self.get('inner')))
    def test_incomplete(self):
        self.assertNotEqual(self.runit(lambda a:Process(0)),0)
        self.assertEqual(self.get()['first']['stage'],'inner')
    def test_bad_event(self):
        for k,v in [('head_sha','wrong'),('run_attempt',2),('path','other'),('actor',{}),('event','pull_request'),('head_branch','main')]:
            self.assertIsNone(m.exact_run(json.dumps(dict(total_count=1,workflow_runs=[{**self.event,k:v}]))))
        self.event['path']='other'
        self.assertEqual(self.runit(),2)
        self.assertEqual(self.get()['first']['stage'],'verify-run')
    def test_ref_wrong(self):
        self.after=(0,b'wrong')
        self.assertNotEqual(self.runit(),0)
        self.assertEqual(self.get()['first']['stage'],'verify-ref')
        self.assertIn(m.RUN,self.calls)
    def test_too_much(self):
        self.before=(2,b'X'*100000)
        self.assertNotEqual(self.runit(),0)
        self.assertEqual(self.get()['first']['reason'],'output-limit')
        self.assertNotIn(m.PUSH,self.calls)
    def test_timeout(self):
        self.rows[m.PUSH]=(None,)
        self.assertNotEqual(self.runit(),0)
        self.assertEqual(self.get()['first']['reason'],'timeout')
        self.assertIsNone(self.get()['first']['exit'])
        self.assertEqual(self.calls.count(m.PUSH),1)
    def test_before_outage(self):
        def bad(*a):raise OSError()
        self.assertEqual(self.runit(save=bad),73)
        self.assertFalse(self.calls)
        self.assertIn('write-failed',self.log.getvalue())
    def test_inner_outage(self):
        def bad(*a):raise OSError()
        self.inner_save=bad
        self.assertNotEqual(self.runit(),0)
        self.assertNotIn(m.PUSH,self.calls)
        self.assertEqual(self.get()['inner'],'incomplete')
        self.assertEqual(self.get()['first']['stage'],'receipt')
    def test_late_storage_after_rejection(self):
        self.rows[m.PUSH]=(27,b'',b'[remote rejected]')
        def save(p,d):
            if d['push']=='invoked':raise OSError()
            m.write(p,d)
        self.inner_save=save
        self.assertEqual(self.runit(),27)
        self.assertEqual(self.get()['inner'],'incomplete')
        self.assertEqual(self.get()['first'],dict(stage='push',reason='remote-rejected',exit=27))
        self.assertEqual(self.calls.count(m.PUSH),1)
    def test_interrupted_after_spawn(self):
        def crash(args):
            m.write(self.folder/'inner.json',dict(attempt=ID,sha=m.SHA,ref=m.REF,mode='fixture',
                push='invoked',first=None,receiptFault=False,complete=False))
            return Process(1)
        self.assertEqual(self.runit(crash),1)
        self.assertEqual(self.get()['inner'],'incomplete')
        self.assertEqual(self.get()['push'],'invoked')
        self.assertEqual(self.get()['first']['reason'],'interrupted')
    def test_launcher_validation_receipts(self):
        supervisor = Path(shutil.copy(s.ROOT / 'publication_supervisor.py', self.root))
        launcher = self.root / 'publication_launcher.py'
        for case in ('missing', 'altered', 'symlink'):
            with self.subTest(case=case):
                if case == 'altered':
                    launcher.write_bytes(s.LAUNCH.read_bytes() + b'\n')
                elif case == 'symlink':
                    launcher.unlink()
                    launcher.symlink_to(s.LAUNCH)
                r = subprocess.run([sys.executable, '-I', '-B', str(supervisor),
                                    '--approved-once', ID, '0' * 64],
                                   capture_output=True, timeout=5)
                self.assertEqual(r.returncode, 73)
                event = json.loads(r.stderr)
                self.assertEqual(event['attempt'], ID)
                self.assertEqual(event['bridge'], 'command-not-started')
                self.assertIsNone(event['bridgeExit'])
                self.assertEqual(event['first'], dict(stage='launcher-validation',
                                                      reason='unavailable-or-untrusted', exit=None))
                self.assertFalse(self.folder.exists())

    def test_loader_uses_only_verified_sibling(self):
        loader = s._PinnedLauncher()
        with self.assertRaises(ImportError):
            loader.get_filename('another_module')
        with self.assertRaises(OSError):
            loader.get_data(str(s.LAUNCH.with_suffix('.pyc')))
        with patch.dict(sys.modules, publication_launcher=object()), \
                patch.object(Path, 'read_bytes', autospec=True, side_effect=Path.read_bytes) as read:
            loaded = s.load_launcher()
            read.assert_called_once_with(s.LAUNCH)
        self.assertEqual(loaded.__file__, str(s.LAUNCH))
        self.assertEqual(loaded.PUSH, m.PUSH)
        self.assertEqual(loaded.GATES, m.GATES)

    def test_loader_rejects_changed_source(self):
        with patch.object(Path, 'read_bytes', return_value=b''):
            with self.assertRaisesRegex(ValueError, 'launcher-integrity'):
                s.load_launcher()

    def test_tampered_launcher(self):
        shutil.copy(s.ROOT/'publication_supervisor.py',self.root)
        (self.root/'publication_launcher.py').write_text("raise AssertionError()")
        r=subprocess.run([sys.executable,'-IB',str(self.root/'publication_supervisor.py')],capture_output=True,timeout=5)
        self.assertEqual(r.returncode,73)
        self.assertEqual(json.loads(r.stderr)['bridge'],'command-not-started')
        self.assertEqual(json.loads(r.stderr)['first']['stage'],'launcher-validation')
    def test_summary_outage(self):
        self.rows[m.PUSH]=(23,)
        def save(p,d):
            if p.name=='summary.json':raise OSError()
            m.write(p,d)
        self.assertEqual(self.runit(save=save),23)
        self.assertIn('"storage":"failed"',self.log.getvalue())
        self.assertEqual(self.get('inner')['first']['exit'],23)
    def test_stderr_outage(self):
        self.rows[m.PUSH]=(7,)
        with patch.object(m,'signal',return_value=False):
            self.assertEqual(self.runit(),7)
        self.assertEqual(self.get('fallback')['stderrDelivery'],'failed')
        self.assertEqual(self.get('fallback')['first']['exit'],7)
    def grant(self,**changes):
        data=dict(action='authorize-one-creation-push',attempt=ID,expires=int(m.time.time())+400,
                  actor=m.OWNER,transportActorConfirmed=m.OWNER,origin=m.URL,ref=m.REF,
                  sha=m.SHA,tree=m.TREE,blob=m.BLOB,parent=m.BASE)
        data.update(changes)
        b=(json.dumps(data,sort_keys=True,separators=(',',':'))+'\n').encode()
        (self.root/'authority.json').write_bytes(b)
        return hashlib.sha256(b).hexdigest()

    def test_grant_drift(self):
        for changes in [dict(ref='main'),dict(sha='0'*40),dict(actor='guest'),dict(expires=1),
                        dict(transportActorConfirmed=False),dict(extra='push'),dict(attempt='../x')]:
            digest=self.grant(**changes)
            with self.assertRaises(ValueError):m.authorize(self.root,digest)
        self.assertFalse(self.calls)

    def test_controlled_launcher_entry(self):
        digest=self.grant()
        def run(args):
            self.assertEqual(args, [sys.executable, '-I', '-B', str(s.LAUNCH), ID, digest])
            self.assertEqual(self.get('before')['bridge'], 'command-not-started')
            with patch.object(m,'native',return_value=self.spawn):
                return Process(m.main(args[-2:],self.root))
        self.assertEqual(s.supervise(self.root,ID,run,approval=digest),0)
        self.assertEqual(self.get()['mode'],'authorized')
        self.assertEqual(self.get()['disposition'],'ref-and-run-observed')
        self.assertEqual(self.get()['push'],'invoked')
        self.assertEqual(s.supervise(self.root,ID,run,approval=digest),73)
        self.assertEqual(self.calls.count(m.PUSH),1)

    def test_grant_changed_at_bridge(self):
        digest=self.grant()
        def run(args):
            self.grant(ref='main')
            with patch.object(m,'native',side_effect=AssertionError) as adapter:
                rc=m.main(args[-2:],self.root)
                adapter.assert_not_called()
                return Process(rc)
        self.assertEqual(s.supervise(self.root,ID,run,approval=digest),70)
        self.assertFalse(self.calls)

    def test_fixed_native_argv_once(self):
        digest=self.grant()
        self.folder.mkdir(parents=True)
        (self.root/'source'/'.git').mkdir(parents=True)
        with patch.object(m,'private_layout',return_value=self.root),patch.object(m.subprocess,'Popen',return_value=Process()) as launch:
            spawn=m.native(self.root,ID,digest)
            with self.assertRaises(ValueError):spawn(('git','push','other'))
            spawn(m.PUSH)
            with self.assertRaises(PermissionError):spawn(m.PUSH)
            self.assertEqual(launch.call_count,1)
            args,kwargs=launch.call_args
            self.assertEqual(args[0],['/usr/bin/git',*m.PUSH[1:]])
            self.assertFalse(kwargs['shell'])
            self.assertNotIn('GIT_TRACE',kwargs['env'])

    def test_approval_lost_before_push(self):
        def revoked(q):
            if q==m.PUSH:raise m.AuthorityLost()
            return self.spawn(q)
        def start(args):
            return Process(m.record(self.folder,ID,revoked))
        self.assertEqual(self.runit(start),2)
        self.assertEqual(self.get()['first']['reason'],'authority-expired-or-used')
        self.assertEqual(self.get()['push'],'not-started')
        self.assertNotIn(m.PUSH,self.calls)
    def test_repair_preserves_nonpush_and_status(self):
        import publication_repair as repair
        stock = repair.stock
        with patch.object(stock, 'run_git', return_value=7) as original, patch.object(
                stock, 'main', side_effect=lambda: stock.run_git(self.root, 'status')), patch.object(
                m, 'observe_repair_push') as push:
            self.assertEqual(repair.main(), 7)
            original.assert_called_once_with(self.root, 'status')
            self.assertIs(stock.run_git, original)
            push.assert_not_called()

    def test_repair_cli_help(self):
        result = subprocess.run([sys.executable, '-I', '-B', str(Path(__file__).with_name(
            'publication_repair.py')), '--help'], capture_output=True, timeout=5)
        self.assertEqual(result.returncode, 0)
        self.assertIn(b'--apply', result.stdout)

    def test_normal_draft_push_rejection(self):
        import publication_repair as repair
        stock = repair.stock
        original = stock.run_git
        ref=m.SHA+':refs/heads/125-pr-failure-diagnostics'
        with patch.object(m.subprocess,'Popen',return_value=Process(17,b'',b'[remote rejected] SENSITIVE')) as launch:
            with patch.object(stock, 'main', side_effect=lambda: stock.run_git(self.root,'push','origin',ref)):
                with self.assertRaises(stock.StopRepair):
                    repair.main()
            self.assertIs(stock.run_git, original)
            self.assertEqual(launch.call_args.args[0], ('git','-c','core.hooksPath=/dev/null','push','origin',ref))
            launch.assert_called_once()
        log=self.log.getvalue()
        self.assertNotIn('SENSITIVE',log)
        last=json.loads(log.splitlines()[-1])
        self.assertEqual(last['first'],dict(stage='push',reason='remote-rejected',exit=17))
        self.assertEqual(last['push'],'invoked')


    def _lookup_exit(self,expected):
        import os
        d=self.root/'local.git'
        env={'PATH':'/usr/bin:/bin','HOME':str(self.root),'GIT_CONFIG_NOSYSTEM':'1',
             'GIT_CONFIG_GLOBAL':'/dev/null','GIT_ALLOW_PROTOCOL':'file','GIT_TERMINAL_PROMPT':'0'}
        def local(*args,data=None):
            return subprocess.check_output(['git',*args],env=env,cwd=self.root,input=data).decode().strip()
        if expected in (0,2):
            local('init','--quiet','--bare',str(d))
        if expected==0:
            tree=local('--git-dir='+str(d),'mktree',data=b'')
            tip=local('--git-dir='+str(d),'-c','user.name=Fixture','-c','user.email=test@example.invalid',
                      'commit-tree',tree,'-m','unpublished fixture')
            local('--git-dir='+str(d),'update-ref',m.REF,tip)
        def factory(q):
            if q!=m.LOOK or m.PUSH in self.calls:return self.spawn(q)
            self.calls.append(q)
            # Exit 1 is an inert process. Other cases use local-only Git transport.
            cmd=([sys.executable,'-IB','-c','raise SystemExit(1)'] if expected==1 else
                 ['git','ls-remote','--exit-code','--refs',str(d),m.REF])
            return subprocess.Popen(cmd,cwd=self.root,env=env,stdin=subprocess.DEVNULL,
                                    stdout=subprocess.PIPE,stderr=subprocess.PIPE,shell=False)
        def start(args):return Process(m.record(self.folder,ID,factory))
        code=self.runit(start)
        row=next(r for r in self.get('inner')['steps'] if r['stage']=='absent')
        self.assertEqual(row['exit'],expected)
        self.assertEqual(self.calls.count(m.PUSH),int(expected==2))
        self.assertEqual(code==0,expected==2)
        if expected==2:self.assertEqual((row['stdout'],row['stderr']),('empty','empty'))
        if expected==0:self.assertEqual(row['state'],'ref-exists')

    def test_lookup_exit_2_only_admits(self):self._lookup_exit(2)
    def test_lookup_exit_0_exists(self):self._lookup_exit(0)
    def test_lookup_exit_1_silent(self):self._lookup_exit(1)
    def test_lookup_exit_128_unavailable(self):self._lookup_exit(128)

    def test_create_only(self):
        self.assertEqual(m.PUSH[-3:],('--force-with-lease='+m.REF+':',m.URL,m.SHA+':'+m.REF))
        self.assertFalse(set(m.PUSH)&{'--force','-f','--mirror','--all','--tags','--delete'})
        self.rows[m.PUSH]=(0,b'=\t'+m.SHA.encode()+b':'+m.REF.encode()+b'\t[up to date]\n')
        self.assertNotEqual(self.runit(),0)
        self.assertEqual(self.get()['first']['reason'],'creation-unconfirmed')

    def test_native_private_layout(self):
        import os
        (self.root/'source'/'.git').mkdir(parents=True,mode=0o700)
        (self.root/'attempts').chmod(0o700)
        for n in ('authority.json','publication_launcher.py','publication_supervisor.py'):
            (self.root/n).touch(mode=0o600)
        check=lambda:m.check_files(self.root,os.getuid(),self.root.stat().st_dev)
        check()
        with self.assertRaises(ValueError):m.check_files(self.root,os.getuid()+1,self.root.stat().st_dev)
        with self.assertRaises(ValueError):m.check_files(self.root,os.getuid(),-1)
        with patch.object(os,'listxattr',return_value=['system.posix_acl_access']):
            with self.assertRaises(ValueError):check()
        (self.root/'attempts').chmod(0o750)
        with self.assertRaises(ValueError):check()
        (self.root/'attempts').chmod(0o700)
        (self.root/'attempts').rename(self.root/'other')
        (self.root/'attempts').symlink_to(self.root/'other',target_is_directory=True)
        with self.assertRaises(ValueError):check()

    def test_root_and_non_wsl_refused(self):
        with patch.object(m.os,'geteuid',return_value=0):
            with self.assertRaises(ValueError):m.private_layout(self.root)
        with patch.object(m.os,'uname') as info:
            info.return_value.release='other'
            with self.assertRaises(ValueError):m.private_layout(self.root)

    def test_native_host_receipt_and_bridge_exit(self):
        for code in (0,1,2,128):
            rows=[]
            def save(row):
                rows.append(row)
                return True
            def child(args):
                self.assertEqual(rows[0]['bridge'],'command-not-started')
                self.assertEqual(args,s.host_argv('runner',ID,'d'*64))
                return Process(code)
            with patch.object(s.os,'name','nt'),patch.object(s,'bridge',side_effect=child):
                self.assertEqual(s.native_receipt('runner',ID,'d'*64,save),code or 2)
            self.assertEqual(rows[-1]['bridgeExit'],code)
            self.assertFalse(rows[-1]['verified'])
            self.assertEqual(rows[-1]['push'],'unknown')
    def test_native_receipt_failure_prevents_wsl(self):
        with patch.object(s.os,'name','nt'),patch.object(s,'bridge') as b:
            self.assertEqual(s.native_receipt('runner',ID,'d'*64,lambda row:False),73)
            b.assert_not_called()


    def check_issue(self,body,ident):
        self.rows[m.PUSH]=(1,b'',body)
        self.assertEqual(self.runit(),1)
        row=self.get()
        self.assertEqual(row['issue']['id'],ident)
        self.assertEqual(row['issue']['cause'],m.CAUSES[ident])
        self.assertEqual(self.get('inner')['steps'][-3]['issue'],row['issue'])
        self.assertEqual(row['first']['exit'],1)
        self.assertIn(m.CAUSES[ident],self.log.getvalue())
        self.assertNotIn('SENSITIVE',self.log.getvalue()+str(self.get('inner')))

    def test_workflow_denial(self):
        self.check_issue(b"remote: refusing to allow a Personal Access Token to create or update workflow 'SENSITIVE' without workflow scope",'workflow-permission')

    def test_ruleset(self):
        self.check_issue(b'remote: error: GH013: Repository rule violations found for SENSITIVE','GH013')

    def test_secret_withheld(self):
        self.check_issue(b'https://user:SENSITIVE@example.invalid/ Authorization: Bearer SENSITIVE /home/SENSITIVE','withheld')
        self.assertEqual(self.get()['issue']['stderr'],'present')

    def test_no_output(self):
        self.check_issue(b'','silent-exit')
        self.assertEqual(self.get()['issue']['stderr'],'empty')

    def test_replay_file(self):
        import publication_replay as replay
        rows=[]
        with contextlib.redirect_stdout(io.StringIO()) as cap:
            rc=replay.exercise([sys.executable,'-I','-B',str(replay.SELF)],'',lambda row:rows.append(row) or True)
        self.assertEqual(rc,0,rows)
        self.assertTrue(json.loads(cap.getvalue())['replayPassed'])
        self.assertEqual(rows[-1]['issue']['id'],'launch-error')
        self.assertEqual(rows[-3]['firstStage'],'push')

    def test_known_causes_and_evidence(self):
        for body,ident in [(b'fatal: Authentication failed','authentication-failed'),
                           (b'Could not resolve host: SENSITIVE','name-resolution'),
                           (b'Failed to connect to SENSITIVE','connection-failed')]:
            issue=m.issue('unexpected-exit','git',b'',body)
            self.assertEqual(issue['id'],ident)
            self.assertNotIn('SENSITIVE',str(issue))
        self.assertEqual(m.issue('timeout')['sourceClass'],'TimeoutExpired')
        self.assertEqual(m.issue('launch-error',error=FileNotFoundError())['sourceClass'],'FileNotFoundError')

    def test_exact_distribution_argv_and_receipt(self):
        import publication_replay as replay
        exe=r'C:\Windows\System32\wsl.exe'
        self.assertEqual(replay.WSL,[exe,'--distribution','Ubuntu-24.04','--cd','/','--exec'])
        self.assertEqual(s.host_argv('runner',ID,'d'*64),
            [exe,'--distribution','Ubuntu-24.04','--user','runner','--cd','/','--exec',
             '/usr/bin/python3','-I','-B','/home/runner/.base2-publication/publication_supervisor.py',
             '--approved-once',ID,'d'*64])
        rows=[]
        with patch.object(s,'bridge',return_value=Process(1)):
            s.host_bridge(replay.WSL+['/usr/bin/python3'],ID,None,lambda r:rows.append(r) or True)
        self.assertTrue(rows)
        self.assertTrue(all(r['distribution']=='Ubuntu-24.04' for r in rows))

    def test_unsupported_distribution_never_launched(self):
        import publication_replay as replay
        with patch.object(s,'bridge') as child:
            for value in ('Ubuntu','Ubuntu-22.04','Debian','','Ubuntu-24.04 --user root'):
                for args in (replay.WSL.copy(),s.host_argv('runner',ID,'d'*64)):
                    args[2]=value
                    with self.assertRaises(ValueError):s.host_bridge(args,ID,None,lambda r:True)
            child.assert_not_called()

class HandoffPieces(unittest.TestCase):
    def setUp(self):
        import base64, gzip, random
        import publication_handoff as h
        self.h = h
        self.raw = random.Random(6).randbytes(10000)
        packed = gzip.compress(self.raw, mtime=0)
        encoded = base64.b64encode(packed)
        chunks = [encoded[i:i+h.WIDTH] for i in range(0, len(encoded), h.WIDTH)]

        def meta(data):
            return dict(bytes=len(data), sha256=h.sha(data))

        def line(**fields):
            return json.dumps(fields, sort_keys=True, separators=(',', ':')).encode() + b'\n'

        self.lines = [line(width=h.WIDTH, count=len(chunks), raw=meta(self.raw),
                           gzip=meta(packed), base64=meta(encoded))]
        self.lines.extend(line(index=i, total=len(chunks), data=data.decode(), **meta(data))
                          for i, data in enumerate(chunks, 1))
        self.wire = b''.join(self.lines)
        self.pins = [h.sha(self.wire), len(self.raw), h.sha(self.raw)]

    def test_valid_transport_returns_bytes_only(self):
        with patch.object(subprocess, 'Popen') as child:
            self.assertEqual(self.h.verify(self.wire, *self.pins), self.raw)
            child.assert_not_called()

    def test_incomplete_transport_stops_before_decode(self):
        a, b, c, d = self.lines
        cases = [None, b'', self.wire[:-2], a+b+d, a+c+b+d, a+b+b+d, a+b+c+d+d,
                 a+b[:-3]+b'\n'+c+d, self.wire]
        with tempfile.TemporaryDirectory() as root, patch.object(subprocess, 'Popen') as child, \
                patch.object(self.h.base64, 'b64decode') as decode:
            path = Path(root) / 'private-input'
            for i, data in enumerate(cases):
                with self.subTest(i=i), contextlib.redirect_stderr(io.StringIO()) as err:
                    if data is not None:
                        path.write_bytes(data)
                    digest = '0'*64 if data == self.wire else self.h.sha(data or b'')
                    rc = self.h.main([str(path), digest, str(len(self.raw)), self.pins[2]])
                    self.assertEqual(rc, 2)
                    self.assertNotIn(root, err.getvalue())
                    event = json.loads(err.getvalue())
                    self.assertEqual(event['execution'], 'NOT STARTED')
                    self.assertIsNone(event['exit'])
                    self.assertFalse(event['verified'])
            decode.assert_not_called()
            child.assert_not_called()

    def test_independent_raw_size_and_hash(self):
        for size, digest in [(1, self.pins[2]), (len(self.raw), '0'*64)]:
            with self.assertRaises(ValueError):
                self.h.verify(self.wire, self.pins[0], size, digest)


class LinuxReplay(unittest.TestCase):
    def test_native_entry(self):
        import os
        script = Path(__file__).with_name('publication_wsl.py').resolve()
        with tempfile.TemporaryDirectory() as home:
            result = subprocess.run(['/usr/bin/python3', '-I', '-B', str(script)],
                                    capture_output=True, timeout=35, env={'HOME': home, 'PATH': ''})
            self.assertEqual(result.returncode, 0, result.stderr)
            rows = [json.loads(line) for line in result.stdout.splitlines()]
            self.assertTrue(rows.pop()['replayPassed'])
            for case, issue, code in [('rejection', 'workflow-permission', 1),
                                      ('silent', 'silent-exit', 1), ('launch', 'launch-error', None)]:
                items = [r for r in rows if r['case'] == case]
                self.assertEqual(items[0]['bridge'], 'command-not-started')
                self.assertEqual(items[-1]['bridgeExit'], code)
                self.assertEqual(items[-1]['issue']['id'], issue)
                folder = Path(home) / '.base2-replay' / items[0]['attempt']
                self.assertEqual(folder.stat().st_mode & 0o777, 0o700)
                for i, row in enumerate(items):
                    self.assertEqual(json.loads((folder / f'{i}.json').read_bytes()), row)
                if case == 'rejection':
                    self.assertEqual(items[-1]['lookupExit'], 2)
                    self.assertEqual(items[-1]['firstExit'], 1)
                    self.assertEqual(items[0]['argv'], ['/usr/bin/python3', '-I', '-B',
                                     'publication_replay.py', 'linux', items[0]['attempt']])
            self.assertEqual(len({r['attempt'] for r in rows}), 3)

    def test_reject_override_and_shared_ledger(self):
        script = Path(__file__).with_name('publication_wsl.py').resolve()
        with tempfile.TemporaryDirectory() as home:
            ledger = Path(home) / '.base2-replay'
            ledger.mkdir()
            ledger.chmod(0o755)
            for args, code in [(['--approved-once'], 64), ([], 73)]:
                result = subprocess.run(['/usr/bin/python3', '-I', '-B', str(script), *args],
                                        capture_output=True, timeout=5, env={'HOME': home})
                self.assertEqual(result.returncode, code)
                self.assertFalse(list(ledger.iterdir()))
                if code == 73:
                    self.assert_blocked(result, 'ledger', home)

    def assert_blocked(self, result, stage, home):
        self.assertEqual(result.returncode, 73)
        self.assertEqual(result.stdout, b'')
        self.assertNotIn(home.encode(), result.stderr)
        event = json.loads(result.stderr)
        self.assertEqual(event['stage'], stage)
        self.assertFalse(event['replayPassed'])
        self.assertEqual(event['bridge'], 'command-not-started')
        self.assertIsNone(event['bridgeExit'])
        self.assertTrue(event['cause'])

    def test_missing_or_changed_sibling_never_spawns(self):
        import importlib.util
        import os
        script = Path(__file__).with_name('publication_wsl.py')
        spec = importlib.util.spec_from_file_location('offline_replay', script)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as home:
            root = Path(home)
            module.HERE = root
            for name in module.PINS:
                shutil.copyfile(script.with_name(name), root / name)
            target = root / 'publication_replay.py'
            original = target.read_bytes()
            target.unlink()
            previous = os.umask(0o077)
            self.addCleanup(os.umask, previous)
            for case in ('missing', 'changed'):
                with self.subTest(case=case), patch.dict(os.environ, HOME=home), \
                        patch.object(sys, 'argv', [str(script)]), \
                        patch.object(subprocess, 'Popen') as spawn, \
                        contextlib.redirect_stderr(io.StringIO()) as err:
                    if case == 'changed':
                        target.write_bytes(original + b'# changed\n')
                    self.assertEqual(module.run(), 73)
                    spawn.assert_not_called()
                    event = json.loads(err.getvalue())
                    self.assertEqual(event['stage'], 'source')
                    self.assertEqual(event['bridge'], 'command-not-started')
                    self.assertIsNone(event['bridgeExit'])
                    self.assertFalse(list((root / '.base2-replay').iterdir()))

    def test_native_bad_pin_before_launch(self):
        with tempfile.TemporaryDirectory() as home:
            root = Path(home)
            for name in ('publication_wsl.py', 'publication_launcher.py',
                         'publication_supervisor.py', 'publication_replay.py'):
                shutil.copyfile(Path(__file__).with_name(name), root / name)
            (root / 'publication_replay.py').write_text('raise RuntimeError("PRIVATE_MARKER")')
            result = subprocess.run(['/usr/bin/python3', '-I', '-B', str(root / 'publication_wsl.py')],
                                    capture_output=True, timeout=5, env={'HOME': home})
            self.assert_blocked(result, 'source', home)
            self.assertNotIn(b'PRIVATE_MARKER', result.stderr)
            self.assertFalse(list((root / '.base2-replay').iterdir()))

class PowerShellReplayContract(unittest.TestCase):
    def test_reviewed_source_and_sibling_pins(self):
        directory = Path(__file__).resolve().parent
        raw = (directory / 'Invoke-Base2Replay.ps1').read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(),
                         '16592cc27c6b52734f07d4b163bd9397db6872eb0afc8d497a63a9af924b7e94')
        for name in ('publication_replay.py', 'publication_supervisor.py', 'publication_launcher.py'):
            digest = hashlib.sha256((directory / name).read_bytes()).hexdigest()
            self.assertIn(f"'{name}' = '{digest}'", raw.decode('ascii'))

    def test_fixed_fixture_bridge(self):
        script = Path(__file__).with_name('Invoke-Base2Replay.ps1').read_text('ascii')
        for marker in ("$Distro = 'Ubuntu-24.04'", "$info.WorkingDirectory = $PSScriptRoot",
                       "$info.UseShellExecute = $false", "@('--distribution',$Distro,'--exec')",
                       "@('/usr/bin/python3','-I','-B','publication_replay.py','linux',$Token)",
                       "$code = $p.ExitCode", "'command-not-started'; Code=$null",
                       "'simulated-launch','wsl-source','linux-fixture'", "'expected-rejection'"):
            self.assertIn(marker, script)
        self.assertLess(script.index('if ($Simulate) { throw'), script.index('$p.Start()'))

if __name__=='__main__':unittest.main(verbosity=2)
