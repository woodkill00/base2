import sys,collections,copy,hashlib,json,pathlib,subprocess,tempfile,zipfile
D=pathlib.Path(sys.argv[1])
G=pathlib.Path(sys.argv[2])
R='.'
S='7029f5b8ea823f53f56b48bdc2985401a4ea6f54';T='7e722d12e51be117bae501cdfce420f2b3b82945'
Z='a1d28293463b8c0a6289083aa664fde97ced5e545eca27e266796fe3ded60ea3'
DEP='e14ec23a59d7dda04d0f30555e8a7d2789ac98ac97dd82c04e4aa437424d02b2'
sha=lambda b:hashlib.sha256(b).hexdigest()
canonical=lambda x:json.dumps(x,sort_keys=True,separators=(',',':'),ensure_ascii=True,allow_nan=False).encode()
def git(*a):return subprocess.check_output(['git','-C',R,*a])
def build(group,b,s,first,still):
 assert (b['source'],b['tree'])==(S,T) and str(first['runId'])==str(b['run']) and str(first['runAttempt'])==str(b['attempt'])
 assert (first['sourceCommit'],first['sourceTree'],first['cause'])==(S,T,'reference-refused')
 assert (s['scopeCount'],s['passedFrames'],s['failedFrames'],s['usedApproved003'],s['nativeExit'])==(35,141,0,1,1)
 assert s['sandbox']['exactBrowserProcess'] is True and s['sandbox']['renderer']['seccomp']==2
 assert not any(b[k] for k in ('invalid','unavailable','truncated'))
 assert still['nativeVerdict']=='not-inferred' and len(still['rows'])==12 and all(x['result']=='pixels-match-diagnostic' for x in still['rows'])
 ss={x['scope']:x for x in s['scopeResults']};bs={(x['project'],x['caseId']):x for x in b['bindings']}
 assert len(group)==len(ss)==len(bs)==35
 out=[]
 for x in group:
  key=x['project'],x['state'];scope=ss.pop('/'.join(key));r=bs.pop(key)
  assert (x['provider'],x['suite'],x['artifact'],x['source'],x['tree'],str(x['run']),str(x['attempt']))==('azure','media',17281178723,S,T,str(b['run']),str(b['attempt']))
  assert x['fields']==r['differingFields']==scope['bindingDiff']==['dependencyHash'] and not scope.get('blocked') and not scope['failed'] and scope['passed']==scope['total']==len(x['frames'])
  path='react-app/'+r['reference'];assert path==x['reference'] and path.endswith('-env-'+r['environmentHash']+'-'+key[0]+'-linux.json')
  raw=git('show',S+':'+path);assert sha(raw)==x['referenceSha256']==r['referenceManifestSha256']
  m=json.loads(raw);rv=path[:-5]+'.review.json';prior=git('show',S+':'+rv)
  assert sha(prior)==m['review']['recordSha256']
  assert m['binding']['environmentHash']==r['environmentHash']==x['environmentHash']
  assert r['dependencyHash']==x['dependencyHash']==DEP and m['binding']['dependencyHash']!=DEP
  nxt=dict(m['binding'],dependencyHash=DEP)
  assert sha(canonical(nxt))==r['actualBindingSha256'] and sha(canonical(nxt['schedule']))==r['scheduleSha256']
  assert len(m['images'])==len(r['frames'])==len(x['frames'])
  for f,actual,img in zip(x['frames'],r['frames'],m['images']):
   assert f['label']==actual['label'] and f['actualSha256']==actual['actualSha256'] and f['approvedSha256']==img['sha256']
   assert img['name']=='sequence-'+key[1]+'-'+f['label']+'.png'
  out.append(dict(manifestPath=path,reviewPath=rv,priorManifestSha256=sha(raw),priorReviewSha256=sha(prior),proposedBinding=nxt,immutableImages=m['images'],comparison=x['frames']))
 assert not ss and not bs and sum(len(r['comparison']) for r in out)==141
 return dict(schemaVersion=1,decision='unsigned-proposal-not-approval',nativeVerdict='failed-reference-refused',sourceCommit=S,sourceTree=T,provider='azure',artifact=17281178723,artifactZipSha256=Z,run=b['run'],attempt=b['attempt'],requiresExactOwnerApproval=True,imagesChanged=False,rows=out)
def main():
 assert git('rev-parse',S+'^{tree}').decode().strip()==T
 assert sha(G.read_bytes())=='e75a102a2bcccc8e45491fdb2108c9fbe8eb691b63e67065555f11b1a23b1642'
 assert sha((D/'azure.zip').read_bytes())==Z
 group=[x for x in json.loads(G.read_bytes())['rows'] if x['provider']=='azure' and x['suite']=='media']
 with zipfile.ZipFile(D/'azure.zip') as z:
  fixed=[json.loads(z.read(n+'.json')) for n in ('bindings','sequence-summary','first-native','library-still-summary')]
 result=build(group,*fixed)
 for key in ('foreign-provider','actual-pixels','scope','wrong-digest','still-incomplete'):
  g=copy.deepcopy(group);f=copy.deepcopy(fixed)
  if key=='foreign-provider':g[0]['provider']='aws'
  if key=='actual-pixels':g[0]['frames'][0]['actualSha256']='0'*64
  if key=='scope':g.pop()
  if key=='wrong-digest':f[0]['bindings'][0]['actualBindingSha256']='0'*64
  if key=='still-incomplete':f[3]['rows'].pop()
  try:build(g,*f)
  except AssertionError:pass
  else:raise AssertionError('accepted '+key)
 return result
if __name__=='__main__':print(json.dumps(main(),sort_keys=True,indent=2))
