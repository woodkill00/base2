import hashlib,json,subprocess,sys,zipfile
from pathlib import Path
d=Path(sys.argv[1]); src='43ec87c543b741ce3e47207d10df2ceb08b799d9'; tree='f81eece7d58ef73ceed1887fb92e3e6ac156c276'
dep='30b3fbf67ae6dce740415bf9e3bc9b227a9216874f4950d0f1958311e6e98372'; run='50380707499'
def sha(x):return hashlib.sha256(x).hexdigest()
def git(*args): return subprocess.check_output(['git',*args],timeout=10,stderr=subprocess.DEVNULL)
def raw(path):return git('show',f'{src}:{path}')
def need(ok,label):
 if not ok: raise ValueError(label)
archive=d/'aws.zip'; ah='0e4192e6a6b6ebb27337773860e96cb633b46dc3d8ffce724dcedde2fa1688e5'
need(sha(archive.read_bytes())==ah and git('rev-parse',src+'^{tree}').decode().strip()==tree,'source-or-archive')
suites={'volcano':('chromium','layout/volcano-preservation',2,8,'159.0.8154.58'),
        'workspace':('webkit','workspace/workspace-release',4,26,'26.0')}
with zipfile.ZipFile(archive) as z:
 wanted={'frontend-npm.json',*(f'{s}-{v[0]}{suffix}.json' for s,v in suites.items() for suffix in ('','-host'))}
 need(len(z.infolist())==len(wanted) and set(z.namelist())==wanted and all(0<f.file_size<32768 for f in z.infolist()),'zip-inventory')
 data={f:json.loads(z.read(f)) for f in wanted}
pins=json.loads((d/'pr107-adjacent-targets.json').read_text())
approved_form_relink={
 'named-route-f07688a6603ccb2cfb12':('7408933f7ff48a1e86d0b2337f74e85cf2a4c0aba81b03b3f7c2d3dbe19dccca','d0c57404324d4ec0e8be20b52f6bf88f8552f89a6b5902440b9cbc06ff744fe4'),
 'named-route-4aca76737b8f900cafe4':('c378cc9ecc9f3e07a1c67ad85021f60167ab84e8bfa7c0320e04a2a93ed2bca9','b476370cb8eda4495b21b251209ad6965b96877700e247a52803e095ad3027a9')}
rows=[]; nonidentical=[]
for suite,(engine,spec,num,frames,ver) in suites.items():
 stem=f'{suite}-{engine}'; e=data[stem+'.json']; h=data[stem+'-host.json']
 need([e[k] for k in ('source','tree','run','attempt','suite','engine','blockers','nativeExits')]
      ==[src,tree,run,'1',suite,engine,[],[1]],'scope-proof-identity')
 need(h['runtimeProofStatus']=='verified-runtime-records' and h['firstObservedCause']=='sequence-binding' and h['wrapperExit']==1,'native-cause')
 r,=h['runtimeEvidence']; env=r['environmentHash']; fields=json.loads(r['serializedPreimage'])['runtime']
 need(sha(r['serializedPreimage'].encode())==env and fields==r['runtimeFields'] and r['engine']==engine
      and (fields['kernel'],fields['runnerVersion'],fields['browserVersion'],fields['node'])==
     ('7.0.0-1018-aws','20261129.29.1',ver,'v24.20.0'),'runtime-proof')
 expected={(x['project'],x['state']) for x in pins[f'aws:{suite}:{engine}']['scopes']}
 need(len(e['rows'])==e['expectedScopes']==e['scopeCount']==num and
      e['frameCount']==e['frameMatches']==frames and {(x['project'],x['state']) for x in e['rows']}==expected,'scope-inventory')
 for x in e['rows']:
    project,state=x['project'],x['state']; prefix='react-app/e2e/'+spec+'.spec.ts-snapshots/'
    target=f'{prefix}sequence-{state}-env-{env}-{project}-linux.json'; legacy=f'{prefix}sequence-{state}-{project}-linux.json'
    path,old=next((a,b) for a,b in [(k,raw(k)) for k in ([target,legacy] if suite=='workspace' else [legacy])] if sha(b)==x['referenceSha256'])
    m=json.loads(old); binding=m['binding']; updated={**binding,'dependencyHash':dep,'environmentHash':env}
    need((binding['project'],binding['state'],x['dependencyHash'],x['environmentHash'])==(project,state,dep,env)
         and sorted(k for k in binding if binding[k]!=updated[k])==x['differingFields'],'binding-change')
    for img,frame in zip(m['images'],x['frames'],strict=True):
        label=frame['label']; name=f'sequence-{state}-{label}'
        committed=sha(raw(prefix+name+'-'+project+'-linux.png'))
        need(img['name']==name+'.png' and committed==frame['approvedSha256'] and frame['match'] is True,'visual-reference')
        if committed!=img['sha256']:
            need(suite=='volcano' and label in ('overview','000') and
                 (img['sha256'],committed)==approved_form_relink[state] and
                 img['sha256']==frame['historicalManifestFrameSha256'],'unapproved-pixel-reference')
        if frame['actualSha256']!=committed:
            need(suite=='volcano' and label in ('001','002'),'unexpected-capture-digest-drift')
            nonidentical.append(dict(project=project,state=state,label=label,savedDigest=frame['actualSha256'],referenceDigest=committed))
        img['sha256']=committed
    rows.append(dict(suite=suite,project=project,state=state,prior=path,priorSHA256=sha(old),
                     target=target,manifest={**m,'binding':updated}))
need(len(rows)==6 and len(nonidentical)==4,'proposal-inventory')
p=dict(schemaVersion=1,provider='aws',source=src,tree=tree,evidenceRun=run,evidenceJob='155432923488',archiveSHA256=ah,
       requiresOwnerApproval=True,additionalImagesChanged=0,scopeCount=6,frameCount=34,
       comparisonMatchedButDifferentBytes=sorted(nonidentical,key=lambda x:(x['state'],x['label'])),
       records=sorted(rows,key=lambda x:x['target']))
out=(json.dumps(p,sort_keys=True,separators=(',',':'))+'\n').encode()
(d/'proposal.json').write_bytes(out)
print('6 metadata records; 34 reference digests verified; 30 captures byte-identical; 4 passed comparison with different PNG digests; no replacements:',sha(out))
