import sys,copy,hashlib,json,pathlib,subprocess,tempfile,zipfile
D=pathlib.Path(sys.argv[1])
G=pathlib.Path(sys.argv[2])
R='.'
S='7029f5b8ea823f53f56b48bdc2985401a4ea6f54';T='7e722d12e51be117bae501cdfce420f2b3b82945'
Z='baaf8186fb8f978e68e51ae4fd634c0df37920c9aea58f0c7d8d2e7d3e77e259'; GD='3cf294c12a83b6fd13338b782147a797e6d33853b310143f25300aa96d685f51'
DEP='e14ec23a59d7dda04d0f30555e8a7d2789ac98ac97dd82c04e4aa437424d02b2'
RUN='50413293753'; A=17282135793
SUITES={'journeys-chromium':(1,4),'journeys-other':(1,4),'volcano-chromium':(22,88),'workspace-chromium':(20,170)}
sha=lambda b:hashlib.sha256(b).hexdigest()
def git(*a):return subprocess.check_output(['git','-C',R,*a])
def build(g,docs,hosts):
 assert len(g)==44
 result=[]
 for suite,(count,frames) in SUITES.items():
  doc=docs[suite];host=hosts[suite]
  assert (doc['source'],doc['tree'],str(doc['run']),str(doc['attempt']))==(S,T,RUN,'1')
  assert doc['nativeExits']==[1] and doc['blockers']==[] and not doc['missingScopes'] and doc['frameMatches']==doc['frameCount']
  rows={(r['project'],r['state']):r for r in doc['rows']};assert len(rows)==len(doc['rows'])
  if suite=='journeys-other':
   assert rows.pop(('firefox','journey-contact-received'))
  group=[x for x in g if x['suite']==suite];assert len(group)==len(rows)==count
  proofs={r['environmentHash']:r for r in host['runtimeEvidence']}
  for x in group:
   assert (x['provider'],x['artifact'],x['source'],x['tree'],str(x['run']),str(x['attempt']))==('azure',A,S,T,RUN,'1')
   p,state=x['project'],x['state']; r=rows.pop((p,state));e=x['environmentHash']
   assert e==r['environmentHash'] and e in proofs
   assert proofs[e]['engine']==('chromium' if p.startswith('chromium') else 'webkit')
   assert r['dependencyHash']==x['dependencyHash']==DEP and r['differingFields']==x['fields']==['dependencyHash']
   ref=x['reference']; folder=ref.rsplit('/',1)[0]
   target=folder+'/sequence-'+state+'-env-'+e+'-'+p+'-linux.json'
   assert ref in (target,folder+'/sequence-'+state+'-'+p+'-linux.json')
   raw=git('show',S+':'+ref); assert sha(raw)==x['referenceSha256']==r['referenceSha256']
   m=json.loads(raw); prior=git('show',S+':'+ref[:-5]+'.review.json')
   assert sha(prior)==m['review']['recordSha256']
   review=json.loads(prior);assert git('rev-parse',review['sourceCommit']+'^{tree}').decode().strip()==review['sourceTree']
   git('merge-base','--is-ancestor',review['sourceCommit'],S)
   b=m['binding'];assert b['state']==state and b['project']==p and b['environmentHash']==e and b['dependencyHash']!=DEP
   assert len(m['images'])==len(r['frames'])==len(x['frames'])
   assert len({f['label'] for f in x['frames']})==len(x['frames'])
   for f,actual,img in zip(x['frames'],r['frames'],m['images']):
    assert all(f[k]==actual[k] for k in ('label','approvedSha256','actualSha256')) and actual['match'] is True
    assert img['name']=='sequence-'+state+'-'+f['label']+'.png' and f['approvedSha256']==img['sha256']
    path=folder+'/'+img['name'][:-4]+'-'+p+'-linux.png';assert sha(git('show',S+':'+path))==img['sha256']
   assert any(f['actualSha256']!=f['approvedSha256'] for f in x['frames'])
   result.append(dict(suite=suite,project=p,state=state,priorManifestPath=ref,priorManifestSha256=sha(raw),priorReviewSha256=sha(prior),manifestPath=target,reviewPath=target[:-5]+'.review.json',proposedBinding=dict(b,dependencyHash=DEP),immutableImages=m['images'],comparison=x['frames'],runtime=proofs[e]))
  assert not rows and sum(len(x['comparison']) for x in result if x['suite']==suite)==frames
 assert len(result)==44 and sum(len(x['comparison']) for x in result)==266
 return dict(schemaVersion=1,decision='unsigned-proposal-not-approval',requiresExactOwnerApproval=True,priorNativeVerdict='failed',sourceCommit=S,sourceTree=T,provider='azure',archiveSha256=Z,artifact=A,run=RUN,attempt='1',pngChanges=False,rows=result)
def main():
 assert git('rev-parse',S+'^{tree}').decode().strip()==T
 assert sha(G.read_bytes())==GD and sha((D/'adjacent.zip').read_bytes())==Z
 g=[x for x in json.loads(G.read_bytes())['rows'] if x['suite'] in SUITES]
 with zipfile.ZipFile(D/'adjacent.zip') as z:
  docs={k:json.loads(z.read(k+'.json')) for k in SUITES}
  host={k:json.loads(z.read(k+'-host.json')) for k in SUITES}
 ret=build(g,docs,host)
 for label in ('missing','wrong-provider','wrong-runtime','actual-digest','wrong-reference','native-verdict'):
  a=copy.deepcopy(g);b=copy.deepcopy(docs);c=copy.deepcopy(host)
  if label=='missing':a.pop()
  if label=='wrong-provider':a[0]['provider']='aws'
  if label=='wrong-runtime':c['journeys-chromium']['runtimeEvidence']=[]
  if label=='actual-digest':a[0]['frames'][0]['actualSha256']='0'*64
  if label=='wrong-reference':a[0]['referenceSha256']='0'*64
  if label=='native-verdict':b['journeys-other']['nativeExits']=[0]
  try:build(a,b,c)
  except (AssertionError,KeyError):pass
  else:raise AssertionError('accepted '+label)
 return ret
if __name__=='__main__':print(json.dumps(main(),sort_keys=True,indent=2))
