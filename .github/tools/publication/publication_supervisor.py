"""WSL Python 3 supervisor. No shell. Pinned launcher, publication disabled by default."""
import hashlib,importlib.abc,importlib.util,json,os,subprocess,sys,uuid,time,re
from pathlib import Path
DISTRO="Ubuntu-24.04"
ROOT=Path(__file__).resolve().parent
LAUNCH=ROOT/'publication_launcher.py'
PIN='c91deff8c93f9d83324fcdf3e1e6d8891f0c90e1013addd6a51aeca35872cb31'

def verify():
    if (LAUNCH.is_symlink() or LAUNCH.resolve() != LAUNCH or not LAUNCH.is_file()):
        raise ValueError('launcher-integrity')
    raw = LAUNCH.read_bytes()
    if hashlib.sha256(raw).hexdigest() != PIN:
        raise ValueError('launcher-integrity')
    return raw


class _PinnedLauncher(importlib.abc.SourceLoader):
    """Expose only the reviewed sibling source. Never read a bytecode cache."""

    def get_filename(self, fullname):
        if fullname != 'publication_launcher':
            raise ImportError('unexpected launcher')
        return str(LAUNCH)

    def get_data(self, path):
        if path != str(LAUNCH):
            raise OSError('unexpected launcher path')
        return verify()


def load_launcher():
    loader = _PinnedLauncher()
    spec = importlib.util.spec_from_loader('publication_launcher', loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


if __name__!='__main__':m=load_launcher()

def argv(token,windows):
    if not m.valid(token):raise ValueError()
    if windows:raise ValueError()
    return [sys.executable,'-I','-B',str(LAUNCH),token]

def host_argv(user,token,digest):
    """Argument contract for the managed Windows caller. This function does not launch WSL."""
    if (not re.fullmatch('[a-z_][a-z0-9_-]{0,31}',user) or user=='root' or
        not m.valid(token) or not re.fullmatch('[a-f0-9]{64}',digest)):raise ValueError()
    return [r'C:\Windows\System32\wsl.exe','--distribution',DISTRO,'--user',user,'--cd','/','--exec',
            '/usr/bin/python3','-I','-B','/home/'+user+'/.base2-publication/publication_supervisor.py',
            '--approved-once',token,digest]



def native_receipt(user,token,digest,store):
    """Managed Windows caller supplies a durable exclusive first-write sink.
    It must return True only after successful persistence. No Windows files
    are chosen or created by this module. One call, no fallback execution.
    """
    return host_bridge(host_argv(user,token,digest),token,digest,store)


def host_bridge(args,token,digest,store):
    selected=None
    if args and str(args[0]).lower().endswith('wsl.exe'):
        if args[1:3]!=['--distribution',DISTRO] or args.count('--distribution')!=1 or '-d' in args:
            raise ValueError('unsupported-distribution')
        selected=DISTRO
    row=dict(schemaVersion=1,distribution=selected,mode='fixture' if digest is None else 'authorized',attempt=token,bridge='command-not-started',bridgeExit=None,
             push='unknown',at=m.stamp())
    def emit():
        try:return store(dict(row)) is True
        except Exception:return False
    if (os.name!='nt' and digest is not None) or not emit():return 73
    try:
        child=bridge(args)
    except OSError as exc:
        row.update(bridge='launch-error',errno=exc.errno,issue=m.issue('launch-error',error=exc))
        if not emit():m.signal(row)
        return 2
    row.update(bridge='started')
    stored=emit()
    rc,out,err,issue=m.collect(child,230)
    row.update(bridge=issue or 'exited',bridgeExit=rc,stdout=m.label(out),stderr=m.label(err))
    # The authoritative receipt is in the WSL ledger. Only project allowlisted fields.
    try:
        d=json.loads(err)
        if (out or issue or d['attempt']!=token or d['approval']!=digest or d['mode']!=row['mode']
            or d['push'] not in ('not-started','intent-only','invoked','launch-error')
            or d['inner'] not in ('recorded','incomplete','missing-or-invalid','not-checked')):
            raise ValueError()
        row.update(push=d['push'],inner=d['inner'])
        if d.get('issue'):row['issue']=m.safe_issue(d['issue'])
        if type(d.get('lookupExit')) is int:row['lookupExit']=d['lookupExit']
        if d.get('first'):
            first=d['first']
            if first['stage'] in {x[0] for x in m.GATES}|{'push','verify-ref','verify-run','receipt','bridge','inner','outer-storage'}:
                row['firstStage']=first['stage']
                if type(first['exit']) is int:row['firstExit']=first['exit']
        ok=(digest is not None and rc==0 and d['bridgeExit']==0 and d['push']=='invoked' and d['inner']=='recorded'
            and d['first'] is None and d['storage']=='ok' and d['disposition']=='ref-and-run-observed')
    except (ValueError,TypeError,KeyError,RecursionError):
        row['inner']='missing-or-invalid'
        row['issue']=m.issue(issue or ('nonzero-exit' if rc else 'unavailable'),'bridge',out,err)
        ok=False
    row.update(startReceipt=stored,verified=bool(ok and stored))
    if not emit():
        m.signal(row)
        return rc or 73
    return rc or (0 if row['verified'] else 2)

def bridge(args):
    return subprocess.Popen(args,shell=False,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE,close_fds=True)

def read_inner(folder,token,mode):
    path=folder/'inner.json'
    recovery=folder/'emergency.json'
    if recovery.exists() and (not path.exists() or recovery.stat().st_mtime_ns>=path.stat().st_mtime_ns):
        path=recovery
    if path.is_symlink() or path.stat().st_size>m.LIMIT:raise ValueError()
    d=json.loads(path.read_bytes())
    if (d['attempt']!=token or d['sha']!=m.SHA or d['ref']!=m.REF or
        d['mode']!=mode or type(d['complete']) is not bool):
        raise ValueError()
    if d['push'] not in ('not-started','intent-only','invoked','launch-error'):raise ValueError()
    first=d['first']
    if not first and not d['complete']:
        first=dict(stage='receipt',reason='interrupted',exit=None)
    if first:
        if (first['stage'] not in {x[0] for x in m.GATES}|{'push','verify-ref','verify-run','admission','receipt'} or
            first['reason'] not in ('creation-unconfirmed','authority-expired-or-used','interrupted','write-failed','disabled','launch-error','ref-exists','silent-exit','unexpected-exit',
                'absence-ambiguous','mismatch','run-not-confirmed','remote-rejected','output-limit','timeout',
                'stream-unavailable','contradictory-output') or
            (first['exit'] is not None and type(first['exit']) is not int)):raise ValueError()
        first={k:first[k] for k in ('stage','reason','exit')}
    else:
        steps=d['steps']
        if (mode=='disabled' or d['push']!='invoked' or d['receiptFault'] is not False or
            [s['stage'] for s in steps]!=[x[0] for x in m.GATES]+['push','verify-ref','verify-run'] or
            any(s['state']!='passed' or type(s['exit']) is not int or
                s['exit']!=(2 if s['stage']=='absent' else 0) for s in steps) or
            type(d['run']) is not int or d['run']<=0):raise ValueError()
    detail=m.safe_issue(d.get('issue')) if d['complete'] else m.issue('interrupted')
    lookup=next((x['exit'] for x in d.get('steps',[]) if x.get('stage')=='absent'),None)
    return first,d['push'],(d['receiptFault'] or not d['complete'] or path==recovery),detail,lookup

def supervise(root=ROOT,token=None,start=bridge,save=None,approval=None):
    if save is None:save=m.write
    token='AP-'+uuid.uuid4().hex if token is None else token
    if not m.valid(token):return 64
    folder=root/'attempts'/token
    began=time.monotonic()
    data=dict(schemaVersion=1,distribution=DISTRO if approval else None,approval=approval,attempt=token,at=m.stamp(),bridge='command-not-started',bridgeExit=None,
              inner='not-checked',push='unknown',first=None,storage='ok',mode='authorized' if approval else ('disabled' if start is bridge else 'fixture'))
    def fail(stage,reason,code=None,detail=None):
        if data['first'] is None:
            data['first']=dict(stage=stage,reason=reason,exit=code)
            data['issue']=detail or m.issue(reason)
    def persist(name):
        try:save(folder/name,data);return True
        except OSError:
            data['storage']='failed'
            fail('outer-storage','write-failed')
            m.signal(data)
            return False
    try:
        folder.mkdir(parents=not approval,mode=0o700,exist_ok=False)
        m.sync_directory(folder.parent)
    except OSError as e:
        fail('reserve','already-used' if isinstance(e,FileExistsError) else 'unavailable')
        data['storage']='unavailable'
        m.signal(data)
        return 73
    if not persist('before.json'):return 73
    try:
        verify()
        args=argv(token,os.name=='nt')
        if approval:
            if start is bridge:m.private_layout(root,token)
            m.authorize(root,approval,token)
            args.append(approval)
        child=start(args)
    except (OSError,ValueError) as e:
        data.update(bridge='launch-error',errno=getattr(e,'errno',None))
        reason='validation-error' if isinstance(e,ValueError) else 'launch-error'
        fail('bridge',reason,detail=m.issue(reason,error=e))
    else:
        data.update(bridge='started')
        persist('bridge.json')
        rc,out,err,problem=m.collect(child,210)
        data.update(bridge=problem or 'exited',bridgeExit=rc,stdout=m.label(out),stderr=m.label(err))
        try:
            first,push,fault,detail,lookup=read_inner(folder,token,data["mode"])
            if type(lookup) is int:data['lookupExit']=lookup
            data.update(inner='incomplete' if fault else 'recorded',push=push)
            if first:data.update(first=first,issue=detail)
        except (ValueError,KeyError,TypeError,OSError,RecursionError):
            data['inner']='missing-or-invalid'
        if problem or rc!=0:
            reason=problem or ('silent-exit' if not out and not err else 'nonzero-exit')
            fail('bridge',reason,rc,m.issue(reason,'bridge',out,err))
        if data['inner']!='recorded':fail('inner','missing-or-incomplete')
    data['elapsedMs']=int((time.monotonic()-began)*1000)
    data['disposition']='blocked' if data['first'] else ('ref-and-run-observed' if approval else 'fixture-observed')
    if not persist('summary.json'):
        data['disposition']='blocked'
        persist('fallback.json')
    if not m.signal(data):
        data['stderrDelivery']='failed'
        persist('fallback.json')
    return data['bridgeExit'] or (2 if data['first'] else 0)

if __name__=='__main__':
    os.umask(0o077)
    if len(sys.argv)!=1 and (len(sys.argv)!=4 or sys.argv[1]!='--approved-once' or
          not re.fullmatch('AP-[a-f0-9]{32}',sys.argv[2]) or
          not re.fullmatch('[a-f0-9]{64}',sys.argv[3])):sys.exit(64)
    token=sys.argv[2] if len(sys.argv)>1 else 'AP-'+uuid.uuid4().hex
    try:
        if os.name!='posix' or Path(__file__).absolute()!=Path(__file__).resolve():raise ValueError()
        m=load_launcher()
    except Exception:
        failure=dict(attempt=token,bridge='command-not-started',bridgeExit=None,
                     first=dict(stage='launcher-validation',reason='unavailable-or-untrusted',exit=None))
        print(json.dumps(failure),file=sys.stderr,flush=True)
        sys.exit(73)
    if len(sys.argv)==1:sys.exit(supervise(token=token))
    try:
        m.private_layout(ROOT)
        m.authorize(ROOT,sys.argv[3],token)
    except Exception:
        m.signal(dict(attempt=token,bridge='command-not-started',reason='authority-or-location-invalid'))
        sys.exit(77)
    sys.exit(supervise(token=token,approval=sys.argv[3]))
