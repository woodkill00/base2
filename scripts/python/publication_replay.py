"""Offline replay only. No grant, Git executable, network or workflow."""
import hashlib, json, os, subprocess, sys, tempfile, uuid
from pathlib import Path
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import publication_supervisor as s
m=s.m
SELF=Path(__file__).resolve()
WSL=[r'C:\Windows\System32\wsl.exe','--distribution',s.DISTRO,'--cd','/','--exec']
PY=['/usr/bin/python3','-I','-B']
DENIAL="remote: refusing to allow a GitHub App to create or update workflow without workflows permission"

def inert(name):
    if name=='lookup':return 2
    if name=='reject':
        print(DENIAL,file=sys.stderr)
        return 1
    if name=='runs':
        print('{"total_count":0,"workflow_runs":[]}')
        return 0
    for stage,_,value in m.GATES:
        if stage==name and value:
            print(value)
            return 0
    return 64

def inner(token):
    def spawn(q):
        if q==m.LOOK:name='lookup'
        elif q==m.PUSH:name='reject'
        elif q==m.RUN:name='runs'
        else:name=next(k for k,args,v in m.GATES if args==q)
        return s.bridge([sys.executable,'-I','-B',str(SELF),'inert',name])
    return m.record(Path.cwd()/token,token,spawn)

def linux(token):
    if os.name!='posix' or os.geteuid()==0 or not m.valid(token):return 77
    os.umask(0o077)
    with tempfile.TemporaryDirectory(prefix='publication-replay-',dir='/tmp') as tmp:
        root=Path(tmp)
        def launch(args):
            if args!=s.argv(token,False):raise ValueError()
            return subprocess.Popen([sys.executable,'-I','-B',str(SELF),'inner',token],
                    cwd=root/'attempts',stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,shell=False)
        return s.supervise(root,token,launch)

def mapped():
    def read(*argv):
        p=subprocess.run([*WSL,*argv],capture_output=True,timeout=15,shell=False,
                         stdin=subprocess.DEVNULL)
        if p.returncode or p.stderr or len(p.stdout)>4096:raise ValueError()
        return p.stdout.decode('utf8').rstrip('\n')
    import ctypes
    def reparse(p):
        return bool(p.lstat().st_file_attributes & 0x400)
    if (len(SELF.drive)!=2 or SELF.drive[1]!=':' or
        ctypes.windll.kernel32.GetDriveTypeW(SELF.anchor)!=3 or
        any(reparse(p) for p in [Path(__file__).absolute(),*Path(__file__).absolute().parents])):
        raise ValueError()
    directory=read('/usr/bin/wslpath','-u',str(HERE))
    if not directory.startswith('/mnt/'+SELF.drive[0].lower()+'/') or read('/usr/bin/wslpath','-w',directory).casefold()!=str(HERE).casefold():
        raise ValueError()
    for p in (SELF,HERE/'publication_supervisor.py',HERE/'publication_launcher.py'):
        if reparse(p):raise ValueError()
        path=directory+'/'+p.name
        if read('/usr/bin/realpath','-e',path)!=path:raise ValueError()
        if read('/usr/bin/sha256sum',path).split(' ',1)[0]!=hashlib.sha256(p.read_bytes()).hexdigest():
            raise ValueError()
    return directory+'/'+SELF.name

def exercise(prefix,missing,store):
    token='AP-'+uuid.uuid4().hex
    rows=[]
    def emit(row):
        rows.append(row)
        return store(row)
    rc=s.host_bridge([*prefix,'linux',token],token,None,emit)
    last=rows[-1]
    good=(rc==1 and last.get('lookupExit')==2 and last.get('firstStage')=='push' and
          last.get('firstExit')==1 and last.get('issue',{}).get('id')=='workflow-permission'
          and last.get('push')=='invoked' and last.get('inner')=='recorded' and last.get('startReceipt'))
    rc=s.host_bridge([missing],'AP-'+uuid.uuid4().hex,None,emit)
    ok=(rc==2 and rows[-1].get('bridge')=='launch-error' and rows[-1].get('bridgeExit') is None
        and rows[-1].get('issue',{}).get('id')=='launch-error')
    print(json.dumps(dict(distribution=s.DISTRO if prefix[:len(WSL)]==WSL else None,replayPassed=bool(ok and good),realPushes=0,networkCalls=0)))
    return 0 if ok and good else 2

def main(a):
    if a and os.name=='posix' and len(a)==2:
        if a[0]=='inert':return inert(a[1])
        if a[0]=='inner' and m.valid(a[1]):return inner(a[1])
        if a[0]=='linux':return linux(a[1])
    if a or os.name!='nt' or sys.version_info<(3,10):return 64
    # Caller retains this stream outside the clone. No direct Windows filesystem writes.
    def store(row):
        print(json.dumps(row,separators=(',',':')),flush=True)
        return True
    store(dict(mode='fixture',distribution=s.DISTRO,bridge='command-not-started',stage='mapping'))
    remote=mapped()
    # Empty path cannot create a process. No PATH lookup or alternate executable.
    return exercise([*WSL,*PY,remote],'',store)

if __name__=='__main__':
    try:sys.exit(main(sys.argv[1:]))
    except Exception as e:
        print(json.dumps(dict(replayPassed=False,distribution=s.DISTRO,stage='replay-bootstrap',
              error=type(e).__name__,cause='Replay prerequisites or path verification failed. No live adapter was requested.')))
        sys.exit(2)
