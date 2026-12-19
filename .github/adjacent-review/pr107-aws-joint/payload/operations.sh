#!/usr/bin/bash
set -Eeuo pipefail
umask 077
# Adapter package is pinned by the joint supervisor and protected workflow.
[[ $# == 2 && $1 == /* && $2 =~ ^[0-9]{1,12}$ ]] || exit 2
lane=$1; deadline=$2
[[ -d $lane && ! -L $lane && $(realpath -e -- "$lane") == "$lane" && $(stat -c %u:%a "$lane") == "$(id -u):700" ]]
dir=$(dirname -- "$(realpath -e -- "$0")")
/usr/bin/python3 - "$lane" "$deadline" "$dir" <<'ADAPTER'
import json,os,pathlib,subprocess,sys,time,re,stat,shutil,signal,hashlib
lane=pathlib.Path(sys.argv[1]); deadline=int(sys.argv[2]); root=pathlib.Path(sys.argv[3])
native='not-run'; capture=2; cleanup='incomplete'; cause='preflight-refused'; evidence=None
private=lane/'private'
private_owned=False
def write(name,obj):
 p=lane/name
 with p.open('x',encoding='utf8') as f:
  f.write((json.dumps(obj,sort_keys=True) if isinstance(obj,dict) else obj)+'\n'); f.flush(); os.fsync(f.fileno())
def require(v):
 if not v: raise ValueError('incomplete')
def runtime(d): return isinstance(d,dict) and d.get('kernel')=='7.0.0-1018-aws' and d.get('runnerVersion')=='20261129.29.1' and d.get('browserVersion')=='159.0.8154.58'
active=None
def stop_child():
 if active is not None:
  try: os.killpg(active.pid,signal.SIGKILL)
  except ProcessLookupError: pass
def interrupted(signum,frame):
 stop_child()
 raise TimeoutError()
signal.signal(signal.SIGTERM,interrupted)
signal.signal(signal.SIGINT,interrupted)
def digest(s): return isinstance(s,str) and re.fullmatch('[0-9a-f]{64}',s)
try:
 # Platform admission itself is held by the protected outer workflow; prevent argv-controlled adapters.
 pins={'operations-prepare.sh': '8cbb786e98f58d80885bba2757f175f2c94dfbceb93e186e7ae07838d351fc84', 'operations-capture.sh': 'cd865b0e1a1fb83d62195ab4161a01563a249c6d81b292a4e2bcafa3033cfe47', 'operations-cleanup.sh': '98fab4f2770dd88495bad599d2c3e620fc38b5082a361b1b149af8cef2495ee2'}
 for name,want in pins.items():
  p=root/name; require(p.is_file() and p.resolve()==p and hashlib.sha256(p.read_bytes()).hexdigest()==want)
 require(not private.exists() and not private.is_symlink())
 private.mkdir(mode=0o700)
 private_owned=True
 for name in ('safe.json','verdict','cleanup'):require(not (lane/name).exists() and not (lane/name).is_symlink())
 env=os.environ.copy()
 for k in ('GH_TOKEN','GITHUB_TOKEN','PW_TEST_CONNECT_WS_ENDPOINT','PW_TEST_CONNECT_WS_HEADERS','NODE_OPTIONS'):env.pop(k,None)
 env['BASE2_OPS_PRIVATE']=str(private);env['BASE2_OPS_DEADLINE']=str(deadline)
 def run(name,reserve=8):
  left=int(deadline-time.clock_gettime(time.CLOCK_BOOTTIME))-reserve
  if left<1: raise TimeoutError()
  with (private/(name+'.log')).open('xb') as log:
   global active
   active=subprocess.Popen(['/usr/bin/bash',str(root/('operations-'+name+'.sh'))],env=env,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
   try: return active.wait(timeout=left)
   except (TimeoutError,subprocess.TimeoutExpired): stop_child();active.wait();raise
   finally: active=None
 cause='prepare-failed'
 require(run('prepare')==0)
 cause='capture-evidence-incomplete'
 capture=run('capture')
 f=private/'evidence.jsonl';require(f.resolve()==f and f.is_file() and 0<f.stat().st_size<=131072)
 records=[]
 for line in f.read_text().splitlines():
  if not line.startswith('{'): continue
  d=json.loads(line)
  if d.get('stage') in ('operations-case','operations-dialog-binding'):records.append(d)
 cases=[d for d in records if d['stage']=='operations-case'];proof=[d for d in records if d['stage']=='operations-dialog-binding']
 require(len(cases)==len(proof)==1)
 case,b=cases[0],proof[0]
 require((b.get('sourceCommit'),b.get('sourceTree'))==('7029f5b8ea823f53f56b48bdc2985401a4ea6f54','7e722d12e51be117bae501cdfce420f2b3b82945'))
 require((b.get('runId'),b.get('attempt'))==(env.get('GITHUB_RUN_ID'),env.get('GITHUB_RUN_ATTEMPT')))
 require(b.get('project')=='chromium-high-contrast' and b.get('state')=='operations-cancel' and b.get('target')=='dialog' and b.get('complete') is True)
 require(runtime(b.get('runtime')) and b.get('environmentHash')=='099360a9959ee25205f3b4de1a038e61209de930ab4f999ccbed60b8b9770544')
 frames=b.get('frames');require(isinstance(frames,list) and [x.get('label') for x in frames]==['overview','000'])
 require(all(digest(x.get('actualSha256')) and digest(x.get('approvedSha256')) and x.get('withinUnchangedTolerance') is True for x in frames))
 require(b.get('referenceManifestSha256')=='03a9c3a14f1dc82eb3497df5f5148d05c23f207e914b17327fd6afab3c8adc60')
 require(b.get('approvedImageComparison')=='within-unchanged-tolerance')
 dct={k:b[k] for k in ('sourceCommit','sourceTree','runId','attempt','environmentHash','referenceManifestSha256')}
 evidence=dct|{'frames':[{k:x[k] for k in ('label','actualSha256','approvedSha256','withinUnchangedTolerance')} for x in frames]}
 if capture==0 and case.get('status')=='passed':native='native-pass';cause='none'
 elif capture==1 and case.get('status')=='failed' and case.get('failureCategories')==['operations-cancel-dialog-sequence'] and b.get('manifestError')=='invalid-reference-set':
  native='native-reference-refused';cause='operations-cancel-dialog-sequence'
 else:
  cause='native-case-or-wrapper-failure'
  if capture==1 and case.get('status')=='failed':native='native-case-failure'
except (subprocess.TimeoutExpired,TimeoutError):cause='time-budget-exhausted';capture=124
except (OSError,ValueError,KeyError,TypeError,IndexError):pass
finally:
 if private_owned and private.is_dir() and not private.is_symlink():
  try:
   if run('cleanup',reserve=2)==0:
    # Only the process-owned temp payload. Outer protected roots stay with the workflow.
    require(private.resolve()==private and private.parent==lane and private.stat().st_uid==os.getuid())
    shutil.rmtree(private);require(not private.exists() and not private.is_symlink());cleanup='verified'
  except (OSError,ValueError,TypeError,TimeoutError,subprocess.TimeoutExpired):pass
 write('safe.json',dict(stage='operations',provider='aws',cause=cause,nativeExit=capture,nativeVerdict=native,cleanup=cleanup,evidence=evidence))
 write('cleanup',cleanup)
 write('verdict',native)
sys.exit(124 if capture==124 else 2 if cleanup!='verified' or native=='not-run' else 0 if native=='native-pass' else 1)
ADAPTER
