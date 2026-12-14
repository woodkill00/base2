"""Base2 publication recorder. Explicit external authority required."""
import datetime, json, os, re, subprocess, sys, threading, time
from pathlib import Path

SHA='24a26db83e012af3522cf4bd729e13d5d475af7b'
TREE='23692ea1eadeb696c71b8a7278a58bd3de3be66f'
BASE='cfd6829656bd519f0543d9d7ae34b723abba50f7'
BLOB='7363b4c852fc69095795105d4d80935a2fe68c75'
OWNER='woodkill00'
REPO=OWNER+'/base2'
URL='https://github.com/'+REPO+'.git'
BRANCH='diag/media-339eb1c049e4-once'
REF='refs/heads/'+BRANCH
FILE='.github/workflows/runtime-preflight-once.yml'
LOOK=('git','ls-remote','--exit-code','--refs',URL,REF)
# Exact empty expectation: no existing tip, including an ancestor, may be replaced.
# No leading '+', no --force, no default remote or wildcard expansion.
PUSH=('git','push','--porcelain','--no-follow-tags','--recurse-submodules=no',
      '--force-with-lease='+REF+':',URL,SHA+':'+REF)
RUN=('gh','api','repos/'+REPO+'/actions/runs?event=push&head_sha='+SHA+'&branch=diag%2Fmedia-339eb1c049e4-once&per_page=2')
GATES=(
 ('actor',('gh','api','user','--jq','.login'),OWNER),
 ('origin',('git','remote','get-url','--all','origin'),URL),
 ('push-origin',('git','remote','get-url','--push','--all','origin'),URL),
 ('commit',('git','rev-parse','HEAD'),SHA),
 ('parent',('git','show','-s','--format=%P',SHA),BASE),
 ('tree',('git','rev-parse',SHA+'^{tree}'),TREE),
 ('blob',('git','rev-parse',SHA+':'+FILE),BLOB),
 ('delta',('git','diff','--name-status','--no-renames',BASE,SHA),'A\t'+FILE),
 ('absent',LOOK,None))
LIMIT=32768

def stamp():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()

def valid(token):
    return type(token) is str and bool(re.fullmatch('AP-[a-f0-9]{32}',token))

def write(path, data):
    b=(json.dumps(data,sort_keys=True,separators=(',',':'))+'\n').encode()
    if len(b)>LIMIT: raise OSError()
    tmp=path.with_suffix('.tmp')
    with tmp.open('xb') as f:
        f.write(b)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp,path)
    sync_directory(path.parent)
    if path.read_bytes()!=b: raise OSError()

def signal(data):
    try:
        print(json.dumps(data,separators=(',',':')),file=sys.stderr,flush=True)
        return True
    except (OSError,ValueError):
        return False

def label(b):
    # No arbitrary excerpts, even usernames, URLs or remote hook messages.
    for match,name in [(b'[remote rejected]','remote-rejected'),(b'[rejected]','rejected'),
                       (b'authentication failed','authentication-failed'),(b'permission denied','permission-denied'),
                       (b'could not resolve host','name-resolution'),(b'not a git repository','missing-repository'),
                       (b'workflow scope','workflow-scope'),(b'stale info','lease-conflict')]:
        if match in b.lower(): return name
    return 'redacted' if b else 'empty'

def collect(child,seconds):
    buffers=[bytearray(),bytearray()]
    errors=[]
    def drain(pipe,buf):
        try:
            while True:
                part=pipe.read(4096)
                if not part: break
                buf.extend(part[:max(0,LIMIT+1-len(buf))])
        except (ValueError,OSError): errors.append('stream-unavailable')
    threads=[threading.Thread(target=drain,args=(s,b),daemon=True)
             for s,b in zip((child.stdout,child.stderr),buffers)]
    for t in threads:t.start()
    try: code=child.wait(timeout=seconds)
    except subprocess.TimeoutExpired:
        code=None
        errors.append('timeout')
        try: child.kill();child.wait(timeout=2)
        except (OSError,subprocess.TimeoutExpired): pass
    for t in threads:t.join(1)
    if any(t.is_alive() for t in threads):errors.append('stream-unavailable')
    if any(len(b)>LIMIT for b in buffers):errors.append('output-limit')
    return code,bytes(buffers[0]),bytes(buffers[1]),errors[0] if errors else None

def exact_run(out):
    def unique(pairs):
        if len(dict(pairs))!=len(pairs):raise ValueError()
        return dict(pairs)
    try:
        doc=json.loads(out,object_pairs_hook=unique)
        r,=doc['workflow_runs']
        if (type(doc['total_count']) is int and doc['total_count']==1 and
            r['head_sha']==SHA and r['head_branch']==BRANCH and r['event']=='push' and
            r['repository']['full_name']==REPO and r['actor']['login']==OWNER and
            r['path']==FILE and type(r['run_attempt']) is int and r['run_attempt']==1 and
            type(r['id']) is int and 0<r['id']<10**20):return r['id']
    except (ValueError,TypeError,KeyError,RecursionError):pass


CAUSES={
    'workflow-permission':'GitHub refused workflow creation or update with this credential.',
    'GH013':'GitHub rejected the branch under repository rules (GH013).',
    'GH006':'GitHub rejected the update to a protected branch (GH006).',
    'authentication-failed':'Authentication was unavailable or rejected.',
    'permission-denied':'Permission was denied. Check access for the publishing identity.',
    'name-resolution':'The remote host name could not be resolved.',
    'connection-failed':'The remote could not be reached.',
    'lease-conflict':'Git rejected the expected-absent lease. Check the ref without retrying.',
    'remote-rejected':'The remote rejected publication. Further output was withheld.',
    'rejected':'Git reported a rejection. Further output was withheld.',
    'missing-repository':'Git could not find a local repository.',
    'timeout':'The command exceeded its deadline. The remote result may be unknown.',
    'launch-error':'The local launcher could not start the requested process.',
    'silent-exit':'The process failed without any stdout or stderr.',
    'withheld':'Unclassified error. Output was withheld for privacy.',
    'ref-exists':'The remote branch already exists. Creation is blocked.',
    'absence-ambiguous':'The lookup returned output with exit 2. Absence is unconfirmed.',
    'run-not-confirmed':'No unique matching first-attempt workflow run was confirmed.',
    'creation-unconfirmed':'Git did not confirm exactly one newly created branch.',
    'mismatch':'The observed identity or output did not match the reviewed value.',
    'authority-expired-or-used':'The one-use authorization or its reservation could not be verified.',
    'disabled':'Publication is disabled without a fresh authorization.',
    'stream-unavailable':'A process output stream could not be read completely.',
    'output-limit':'Process output exceeded the safe capture limit.',
    'write-failed':'The recorder could not persist its receipt.',
    'interrupted':'The process stopped before a complete receipt was written.',
    'validation-error':'The launcher identity or approval could not be validated.',
    'unavailable':'The failure could not be attributed from the available evidence.'
}

def issue(reason, command='', out=None, err=None, error=None):
    def availability(b):
        return 'unavailable' if b is None else ('empty' if not b else 'present')
    ident=reason if reason in CAUSES else 'unavailable'
    kind='guard'
    if reason in ('unexpected-exit','remote-rejected','nonzero-exit','silent-exit','lookup-failed'):
        kind='git' if command=='git' else ('github-cli' if command=='gh' else 'process')
        ident='silent-exit' if out==err==b'' else 'withheld'
        if command in ('git','gh'):
            for line in ((err or b'')+b'\n'+(out or b'')).lower().splitlines():
                # Only fixed diagnostic identifiers and text leave this function.
                if (b'refusing to allow' in line and b'create or update workflow' in line and
                    (b'workflow' in line or b'workflows' in line)):
                    ident='workflow-permission';break
                if b'gh013: repository rule violations' in line:ident='GH013';break
                if b'gh006: protected branch' in line:ident='GH006';break
                if any(t in line for t in (b'authentication failed',b'invalid username or token',
                    b'could not read username',b'bad credentials',b'not logged into any github hosts')):
                    ident='authentication-failed';break
                if b'failed to connect to' in line or b'could not connect to server' in line:
                    ident='connection-failed';break
                found=label(line)
                if found in CAUSES and ident not in ('authentication-failed','permission-denied','name-resolution','lease-conflict'):
                    ident=found
    elif reason=='launch-error':
        kind=type(error).__name__ if type(error) in (PermissionError,FileNotFoundError,OSError,NotADirectoryError) else 'OSError'
    elif reason=='timeout':kind='TimeoutExpired'
    elif reason=='stream-unavailable':kind='StreamError'
    return dict(id=ident,cause=CAUSES[ident],sourceClass=kind,stdout=availability(out),stderr=availability(err))


def safe_issue(item):
    if not isinstance(item,dict):return issue('unavailable')
    key=item.get('id')
    kind=item.get('sourceClass')
    if (key not in CAUSES or kind not in ('git','github-cli','process','guard','PermissionError',
        'FileNotFoundError','OSError','NotADirectoryError','TimeoutExpired','StreamError') or
        any(item.get(k) not in ('present','empty','unavailable') for k in ('stdout','stderr'))):
        return issue('unavailable')
    return dict(id=key,cause=CAUSES[key],sourceClass=kind,stdout=item['stdout'],stderr=item['stderr'])

def observation(name,command):
    return dict(stage=name,command=command,state='not-started',exit=None,at=stamp())


def observe_repair_push(root, argv):
    """Keep the ordinary draft repair's existing argv and caller return contract."""
    import uuid
    row=observation('push','git')
    report=dict(schemaVersion=1,attempt=uuid.uuid4().hex,steps=[row],first=None,
                sha=argv[-1].split(':',1)[0],push='not-started',mode='draft-repair')
    start=time.monotonic()
    if not re.fullmatch('[a-f0-9]{40}',report['sha']):raise ValueError()
    if not signal(report):return False
    try:
        child=subprocess.Popen(argv,cwd=root,shell=False,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                               stdin=subprocess.DEVNULL)
    except OSError as exc:
        row.update(state='launch-error',errno=exc.errno,issue=issue('launch-error',error=exc))
        report['push']='launch-error'
    else:
        row['state']='started'
        report['push']='invoked'
        signal(report)
        rc,out,err,error=collect(child,60)
        if not error and rc!=0:
            error='silent-exit' if not out and not err else 'unexpected-exit'
            if 'remote-rejected' in (label(out),label(err)):error='remote-rejected'
        if error:row['issue']=issue(error,'git',out,err)
        row.update(exit=rc,stdout=label(out),stderr=label(err),state=error or 'passed')
    row['ms']=int((time.monotonic()-start)*1000)
    if row['state']!='passed':
        report['issue']=row['issue']
        report['first']=dict(stage='push',reason=row['state'],exit=row['exit'])
    return signal(report) and report['first'] is None


def record(folder,token,spawn=None,save=write,*,authorized=False):
    if not valid(token) or folder.name!=token:raise ValueError()
    report=dict(schemaVersion=1,attempt=token,sha=SHA,ref=REF,mode='authorized' if authorized else ('disabled' if spawn is None else 'fixture'),
                push='not-started',first=None,receiptFault=False,steps=[],run=None,complete=False)
    def fail(stage,reason,code=None,detail=None):
        if report['first'] is None:
            report['first']=dict(stage=stage,reason=reason,exit=code)
            report['issue']=detail or issue(reason)
    def persist():
        try:save(folder/'inner.json',report);return True
        except OSError:
            report['receiptFault']=True
            if report['push']!='invoked':fail('receipt','write-failed')
            signal(dict(attempt=token,first=report['first'],issue=report.get('issue',issue('write-failed')),push=report['push'],receipt='missing-or-incomplete'))
            try:write(folder/'emergency.json',report)
            except OSError:pass
            return False
    # Exclusive reservation, including attempts that never reach the transport.
    with (folder/'claimed').open('xb') as f:
        f.write(token.encode());f.flush();os.fsync(f.fileno())
    sync_directory(folder)
    def step(name,argv,expected=None):
        row=observation(name,argv[0])
        report['steps'].append(row)
        start=time.monotonic()
        post=name.startswith('verify-')
        if name=='push':report['push']='intent-only'
        if not persist() and not post:return False
        try:
            child=spawn(argv)
        except AuthorityLost:
            row.update(state='authority-expired-or-used',issue=issue('authority-expired-or-used'))
            report['push']='not-started'
            fail(name,row['state'])
        except OSError as e:
            row.update(state='launch-error',errno=e.errno,issue=issue('launch-error',error=e))
            if name=='push':report['push']='launch-error'
            fail(name,'launch-error',detail=row['issue'])
        else:
            row['state']='started'
            if name=='push':report['push']='invoked'
            persist()
            code,out,err,problem=collect(child,30 if name=='push' else 12)
            row.update(exit=code,stdout=label(out),stderr=label(err))
            if name=='push' and code==0 and not problem:
                refs=[line for line in out.splitlines() if b'\t' in line]
                created=('*\t'+SHA+':'+REF+'\t[new branch]').encode()
                if refs!=[created]:problem='creation-unconfirmed'
            want=2 if name=='absent' else 0
            if not problem and name=='absent' and code==0:problem='ref-exists'
            if not problem and code!=want:
                problem=('remote-rejected' if name=='push' and 'remote-rejected' in
                         (row['stdout'],row['stderr']) else ('silent-exit' if not out and not err else 'unexpected-exit'))
            if not problem and name=='absent' and (out or err):problem='absence-ambiguous'
            if not problem and expected is not None and (out!=(expected+'\n').encode() or err):problem='mismatch'
            if not problem and name=='verify-run':
                report['run']=exact_run(out)
                if not report['run'] or err:problem='run-not-confirmed'
            if not problem and name=='push' and any(x in ('remote-rejected','rejected') for x in (row['stdout'],row['stderr'])):
                problem='contradictory-output'
            row['state']=problem or 'passed'
            if problem:
                row['issue']=issue(problem,argv[0],out,err)
                fail(name,problem,code,row['issue'])
        row['ms']=int((time.monotonic()-start)*1000)
        persist()
        return row['state']=='passed' and not report['receiptFault']
    if spawn is None:fail('admission','disabled')
    else:
        for name,argv,expected in GATES:
            if not step(name,argv,expected):break
        else:
            step('push',PUSH)
            if report['push']=='invoked':
                step('verify-ref',LOOK,SHA+'\t'+REF)
                step('verify-run',RUN)
    report['complete']=True
    if report['receiptFault']:fail('receipt','write-failed')
    if not persist() and not report['first']:
        fail('receipt','write-failed')
        persist()
    first=report['first']
    return (first['exit'] or 2) if first else 0


# Private staging directory, separate from the repository. Authority must come
# from an independently authenticated operator. A checksum is not a signature.
def authorize(root, digest, token=None):
    import hashlib
    p=root/'authority.json'
    if (not re.fullmatch('[a-f0-9]{64}',digest) or p.is_symlink() or
        not p.is_file() or p.stat().st_size>2048):raise ValueError()
    b=p.read_bytes()
    if hashlib.sha256(b).hexdigest()!=digest:raise ValueError()
    d=json.loads(b)
    t=d['attempt']
    end=d['expires']
    if (type(end) is not int or not time.time()<end<=time.time()+900 or
        not valid(t) or (token is not None and token!=t)):raise ValueError()
    expected=dict(action='authorize-one-creation-push',attempt=t,expires=end,actor=OWNER,
                  transportActorConfirmed=OWNER,origin=URL,ref=REF,sha=SHA,tree=TREE,blob=BLOB,parent=BASE)
    if b!=(json.dumps(expected,sort_keys=True,separators=(',',':'))+'\n').encode():raise ValueError()
    return t

class AuthorityLost(PermissionError):
    pass



def private_layout(root, token=None):
    """Native WSL path only. No drive mapping or permission changes."""
    import pwd, stat
    uid=os.geteuid()
    if uid==0 or uid!=os.getuid() or 'microsoft' not in os.uname().release.lower():
        raise ValueError()
    account=pwd.getpwuid(uid)
    home=Path(account.pw_dir)
    if (not re.fullmatch('[a-z_][a-z0-9_-]{0,31}',account.pw_name)
        or home!=Path('/home')/account.pw_name or Path.home()!=home
        or root!=home/'.base2-publication' or root.resolve(strict=True)!=root):
        raise ValueError()
    for ancestor in (Path('/'),Path('/home'),home):
        info=ancestor.lstat()
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid!=(uid if ancestor==home else 0)
            or info.st_mode & 0o022): raise ValueError()
    check_files(root,uid,home.stat().st_dev,token)
    return home


def check_files(root,uid,device,token=None):
    import stat
    def check(path,directory,private=True):
        info=path.lstat()
        if (info.st_uid!=uid or info.st_dev!=device or path.resolve(strict=True)!=path
            or info.st_mode & 0o7000 or os.path.ismount(path)
            or any(x.startswith('system.posix_acl_') for x in os.listxattr(path,follow_symlinks=False))):
            raise ValueError()
        if directory:
            if (not stat.S_ISDIR(info.st_mode) or info.st_mode & (0o077 if private else 0o022)
                or not os.access(path,os.R_OK|os.W_OK|os.X_OK)):raise ValueError()
        elif not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or stat.S_IMODE(info.st_mode)!=0o600:
            raise ValueError()
    check(root,True)
    check(root/'attempts',True)
    if (root/'.git').exists() or (root.parent/'.git').exists():raise ValueError()
    for name in ('publication_launcher.py','publication_supervisor.py','authority.json'):
        check(root/name,False)
    check(root/'source',True,False)
    check(root/'source'/'.git',True,False)
    if token is not None:
        if not valid(token):raise ValueError()
        check(root/'attempts'/token,True)
        check(root/'attempts'/token/'before.json',False)


def sync_directory(path):
    if os.name=='posix':
        fd=os.open(path,os.O_DIRECTORY|os.O_NOFOLLOW|os.O_RDONLY)
        try:os.fsync(fd)
        finally:os.close(fd)

def native(root,token,digest):
    # No command arguments, environment overrides or target URLs from the grant.
    # Dedicated clean Ubuntu publishing checkout, operator-controlled Git policy.
    home=private_layout(root,token)
    source=root/'source'
    env=dict(PATH='/usr/bin:/bin',HOME=str(home),LANG='C',LC_ALL='C',
             GIT_TERMINAL_PROMPT='0',GIT_NO_REPLACE_OBJECTS='1',GIT_NO_LAZY_FETCH='1',
             GIT_ALLOW_PROTOCOL='https',GH_HOST='github.com',GH_PROMPT_DISABLED='1',
             GH_NO_UPDATE_NOTIFIER='1',GH_NO_EXTENSION_UPDATE_NOTIFIER='1')
    allowed={q for _,q,_ in GATES}|{PUSH,RUN}
    def start(q):
        if q not in allowed:raise ValueError()
        if q==PUSH:
            try:
                private_layout(root,token)
                authorize(root,digest,token)
                with (root/'attempts'/token/'push-once').open('xb') as fp:
                    fp.write(digest.encode());fp.flush();os.fsync(fp.fileno())
                sync_directory(root/'attempts'/token)
            except Exception:raise AuthorityLost() from None
        return subprocess.Popen(['/usr/bin/'+q[0],*q[1:]],cwd=source,env=env,
                                stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE,shell=False,start_new_session=True)
    return start

def main(args,root):
    if len(args) not in (1,2) or not valid(args[0]):return 64
    token=args[0]
    folder=root/'attempts'/token
    try:
        if len(args)==1:return record(folder,token)
        digest=args[1]
        authorize(root,digest,token)
        if folder.is_symlink() or folder.resolve()!=folder:raise ValueError()
        before=json.loads((folder/'before.json').read_bytes())
        if (before['attempt']!=token or before['bridge']!='command-not-started' or
            before['approval']!=digest or before['mode']!='authorized'):raise ValueError()
        return record(folder,token,native(root,token,digest),authorized=True)
    except Exception:
        signal(dict(attempt=token,receipt='unavailable',state='launcher-error'))
        return 70

if __name__=='__main__':
    if Path(__file__).is_symlink() or Path(__file__).absolute()!=Path(__file__).resolve():sys.exit(77)
    os.umask(0o077)
    sys.exit(main(sys.argv[1:],Path(__file__).resolve().parent))
