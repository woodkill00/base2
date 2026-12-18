import hashlib,json,subprocess,sys,zipfile
from pathlib import Path
d=Path(sys.argv[1]); src='43ec87c543b741ce3e47207d10df2ceb08b799d9'; tree='f81eece7d58ef73ceed1887fb92e3e6ac156c276'
dep='30b3fbf67ae6dce740415bf9e3bc9b227a9216874f4950d0f1958311e6e98372'; run='50382953497'
def sha(x):return hashlib.sha256(x).hexdigest()
def verify(ok,label):
 if not ok:raise ValueError(label)
def git(*args):return subprocess.check_output(['git',*args],timeout=12,stderr=subprocess.DEVNULL)
def raw(path):return git('show',f'{src}:{path}')
archive=d/'azure.zip'; digest='b673873e37232d858fa0d3b76bb99c6b6b437b99eb560bdbe5b74e363599ebe3'
verify(sha(archive.read_bytes())==digest and git('rev-parse',src+'^{tree}').decode().strip()==tree,'azure-source-archive')
lanes={'journeys-chromium':('journeys','chromium',1,4,4),'journeys-firefox':('journeys','firefox',1,4,0),
       'journeys-webkit':('journeys','webkit',1,4,1),'volcano-chromium':('volcano','chromium',20,80,80),
       'workspace-chromium':('workspace','chromium',20,170,124)}
specs={'journeys':'journeys/public-journeys','volcano':'layout/volcano-preservation','workspace':'workspace/workspace-release'}
versions={'chromium':'159.0.8154.58','firefox':'146.0.1','webkit':'26.0'}
wanted={'frontend-npm.json',*(k+ext for k,v in lanes.items() for ext in
          (('.json','-host.json','-sandbox.jsonl') if v[1]=='chromium' else ('.json','-host.json')))}
with zipfile.ZipFile(archive) as z:
 verify(set(z.namelist())==wanted and len(z.infolist())==len(wanted)
        and all(0<f.file_size<120000 for f in z.infolist()),'azure-archive-inventory')
 data={f:(json.loads(z.read(f)) if f.endswith('.json') else
          [json.loads(l) for l in z.read(f).splitlines()]) for f in wanted}
pins=json.loads((d/'pr107-adjacent-targets.json').read_text())
rows=[]; diff=[]
for stem,(suite,engine,n,frames,byte_diffs) in lanes.items():
 e=data[stem+'.json'];h=data[stem+'-host.json']
 verify([e[k] for k in ('source','tree','run','attempt','suite','engine','blockers','nativeExits')]==
        [src,tree,run,'1',suite,engine,[],[1]],'aur-identity-'+stem)
 verify((e['scopeCount'],e['expectedScopes'],e['frameMatches'],e['frameCount'])==(n,n,frames,frames)
        and e['missingScopes']==[],'aur-counts-'+stem)
 verify(h['runtimeProofStatus']=='verified-runtime-records' and h['firstObservedCause']=='sequence-binding'
        and h['wrapperExit']==1,'aur-native-'+stem)
 runtime={}
 for r in h['runtimeEvidence']:
    enc=r['serializedPreimage']; f=json.loads(enc)['runtime']; env=r['environmentHash']
    verify(sha(enc.encode())==env and f==r['runtimeFields'] and r['engine']==engine and env not in runtime
         and (f['kernel'],f['runnerVersion'],f['browserVersion'],f['node'])==
             ('7.0.0-1020-azure','20261129.29.1',versions[engine],'v24.20.0'),'aur-runtime-'+stem)
    runtime[env]=f
 if engine=='chromium':
    sand=data[stem+'-sandbox.jsonl']
    verify(all(r['suite']==suite and r['lane']=='adjacent-chromium' for r in sand),'aur-sandbox-identity')
    rr=[r['value'] for r in sand if r['key']=='actual-test-renderer-proof']; verify(len(rr)==1,'aur-renderer-count')
    r,=rr
    verify(r['exactBrowserProcess'] is True and r['renderer']['seccomp']==2 and
          r['renderer']['uid']==r['engine']['uid']>0 and r['renderer']['ns']>r['engine']['ns'] and
          r['renderer']['filters']>r['engine']['filters'],'aur-renderer-sandbox')
 expected={(x['project'],x['state']) for x in pins[f'azure:{suite}:{engine}']['scopes']}
 verify(len(e['rows'])==len(expected)==n and {(x['project'],x['state']) for x in e['rows']}==expected,'aur-scope-'+stem)
 changes=0
 for x in e['rows']:
    project,state=x['project'],x['state'];env=x['environmentHash'];prefix='react-app/e2e/'+specs[suite]+'.spec.ts-snapshots/'
    verify(env in runtime and x['dependencyHash']==dep and x['differingFields']==['dependencyHash'],'aur-scope-binding')
    target=f'{prefix}sequence-{state}-env-{env}-{project}-linux.json'
    old=raw(target); m=json.loads(old); b=m['binding']
    verify(sha(old)==x['referenceSha256'] and (b['project'],b['state'],b['environmentHash'])==(project,state,env)
           and len(m['images'])==len(x['frames'])>0,'aur-baseline')
    for img,frame in zip(m['images'],x['frames'],strict=True):
        label=frame['label'];name=f'sequence-{state}-{label}'
        committed=sha(raw(prefix+name+'-'+project+'-linux.png'))
        verify(img['name']==name+'.png' and committed==frame['approvedSha256']==img['sha256']
               and frame['match'] is True,'aur-reference-image')
        if frame['actualSha256']!=committed:
            changes+=1
            diff.append(dict(project=project,state=state,label=label,savedDigest=frame['actualSha256'],referenceDigest=committed))
    rows.append(dict(suite=suite,project=project,state=state,prior=target,priorSHA256=sha(old),target=target,
                     manifest={**m,'binding':{**b,'dependencyHash':dep}}))
 verify(changes==byte_diffs,'aur-byte-difference-count-'+stem)
p=dict(schemaVersion=1,provider='azure',source=src,tree=tree,evidenceRun=run,evidenceJob='155440925468',archiveSHA256=digest,
       requiresOwnerApproval=True,additionalImagesChanged=0,scopeCount=43,frameCount=262,
       comparisonMatchedButDifferentBytes=sorted(diff,key=lambda x:(x['project'],x['state'],x['label'])),
       records=sorted(rows,key=lambda x:x['target']))
out=(json.dumps(p,sort_keys=True,separators=(',',':'))+'\n').encode()
(d/'azure-proposal.json').write_bytes(out)
print('Azure 43 scopes/262 matches, 53 equal bytes, 209 comparison-only; committed images preserved:',sha(out))
