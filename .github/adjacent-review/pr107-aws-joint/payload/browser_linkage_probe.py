import argparse,json,os,pathlib,re,subprocess,time
LDD='/usr/bin/ldd';READELF='/usr/bin/readelf';LDCONFIG='/sbin/ldconfig'
SUBDIRS={'firefox':('firefox',),'webkit':tuple(f'minibrowser-{b}{suffix}' for b in ('gtk','wpe') for suffix in ('','/bin','/lib','/sys/lib'))}
class Refused(Exception):pass
def require(v,cause):
 if not v:raise Refused(cause)
def probe(engine,root,stop,runner=subprocess.run,clock=time.clock_gettime):
 def run(args,env):
  remaining=stop-clock(time.CLOCK_BOOTTIME)
  if remaining<=0:raise Refused('dependency-probe-timeout')
  try:
   r=runner(args,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=min(10,remaining),check=False)
  except subprocess.TimeoutExpired:raise Refused('dependency-probe-timeout') from None
  except OSError:raise Refused('dependency-probe-tool-unavailable') from None
  require(len(r.stdout)<=131072 and len(r.stderr)<=32768,'dependency-probe-output-limit')
  return r
 require(engine in SUBDIRS and root.is_absolute() and root.is_dir() and root.resolve()==root,'unsafe-browser-cache-root')
 env=dict(PATH='/usr/bin:/bin',LANG='C',LC_ALL='C')
 dirs=[]
 for name in SUBDIRS[engine]:
  d=root/name
  if not d.exists():continue
  require(d.is_dir() and d.resolve()==d,'unsafe-browser-library-path')
  dirs.append(d)
 require(bool(dirs),'browser-bundle-empty')
 lib_env=env|{'LD_LIBRARY_PATH':':'.join(map(str,dirs))}
 checked=set()
 for d in dirs:
  for item in sorted(d.iterdir()):
   if not item.is_file():continue
   target=item.resolve()
   require(root in target.parents,'browser-file-escaped-cache')
   if target in checked:continue
   with target.open('rb') as f:header=f.read(20)
   if not header.startswith(b'\x7fELF'):continue
   require(len(header)==20 and header[4:6]==b'\x02\x01' and header[18:20]==b'\x3e\x00','unsupported-browser-elf')
   require(len(checked)<300,'dependency-elf-inventory-limit')
   inspected=run([READELF,'-lW',str(target)],env)
   require(inspected.returncode==0,'dependency-elf-inspection-failed')
   interps=re.findall(rb'Requesting program interpreter: ([^\]\r\n]+)',inspected.stdout)
   require(not interps or interps==[b'/lib64/ld-linux-x86-64.so.2'],'untrusted-elf-interpreter')
   checked.add(target)
   r=run([LDD,str(target)],lib_env)
   if re.search(rb'=>\s*not found\b',r.stdout):raise Refused('browser-shared-library-missing')
   require(r.returncode==0 and b'=>' in r.stdout,'dependency-ldd-failed-or-unclassified')
 require(bool(checked),'browser-elf-inventory-empty')
 if engine=='webkit':
  r=run([LDCONFIG,'-p'],env)
  require(r.returncode==0,'dependency-library-cache-unavailable')
  require(all(x in r.stdout for x in (b'libGLESv2.so.2',b'libx264.so')),'browser-dlopen-library-missing')
 return len(checked)
def main():
 p=argparse.ArgumentParser();p.add_argument('engine',choices=SUBDIRS);p.add_argument('revision_root',type=pathlib.Path);p.add_argument('deadline',type=int);a=p.parse_args()
 try:
  n=probe(a.engine,a.revision_root,a.deadline)
  result=dict(stage='browser-dependency-preflight',engine=a.engine,status='ready-for-library-linkage',checkedElf=n,nativeVerdict='not-run')
 except (Refused,OSError) as e:
  result=dict(stage='browser-dependency-preflight',engine=a.engine,status='not-run',nativeVerdict='not-run',cause=str(e) if isinstance(e,Refused) else 'dependency-probe-io-error')
  print(json.dumps(result,sort_keys=True));return 124 if result['cause']=='dependency-probe-timeout' else 2
 print(json.dumps(result,sort_keys=True));return 0
if __name__=='__main__':raise SystemExit(main())
