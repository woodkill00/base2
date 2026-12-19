import sys,hashlib,json,pathlib,subprocess,tempfile,zipfile,copy
src='7029f5b8ea823f53f56b48bdc2985401a4ea6f54'; tree='7e722d12e51be117bae501cdfce420f2b3b82945'
repo='.'
archive=pathlib.Path(sys.argv[1])
sha=lambda data:hashlib.sha256(data).hexdigest()
def git(*args):return subprocess.check_output(['git','-C',repo,*args])
def build(row,host):
 assert (row['project'],row['state'],row['differingFields'])==('firefox','journey-contact-received',['dependencyHash'])
 e=row['environmentHash']; assert e=='1486f119fef957b377e23f27b31457581e541c3449ea45d9db5b1ee667b578a5'
 assert len([r for r in host['runtimeEvidence'] if r['engine']=='firefox' and r['environmentHash']==e])==1
 assert row['dependencyHash']=='e14ec23a59d7dda04d0f30555e8a7d2789ac98ac97dd82c04e4aa437424d02b2'
 prefix='react-app/e2e/journeys/public-journeys.spec.ts-snapshots/'
 ref=prefix+'sequence-journey-contact-received-env-'+e+'-firefox-linux.json'
 raw=git('show',src+':'+ref);assert sha(raw)==row['referenceSha256']
 m=json.loads(raw);old=git('show',src+':'+ref[:-5]+'.review.json')
 assert sha(old)==m['review']['recordSha256']
 note=json.loads(old);assert git('rev-parse',note['sourceCommit']+'^{tree}').decode().strip()==note['sourceTree']
 git('merge-base','--is-ancestor',note['sourceCommit'],src)
 assert m['binding']['environmentHash']==e
 assert [f['label'] for f in row['frames']]==['overview','000','001','002'] and len(m['images'])==4
 for f,im in zip(row['frames'],m['images']):
  name='sequence-journey-contact-received-'+f['label']
  assert im['name']==name+'.png' and f['match'] is True and f['actualSha256']==f['approvedSha256']==im['sha256']
  assert sha(git('show',src+':'+prefix+name+'-firefox-linux.png'))==im['sha256']
 b=copy.deepcopy(m['binding']);b['dependencyHash']=row['dependencyHash']
 assert [k for k in b if b[k]!=m['binding'][k]]==['dependencyHash']
 return dict(schemaVersion=1,decision='unsigned-proposal-not-approval',nativeVerdict='not-inferred',sourceCommit=src,sourceTree=tree,artifact=17282135793,provider='azure',run='50413293753',attempt='1',reference=ref,reviewPath=ref[:-5]+'.review.json',priorManifestSha256=sha(raw),priorReviewSha256=sha(old),proposedBinding=b,immutableImages=m['images'],retainedFrameCount=4)
def main():
 assert git('rev-parse',src+'^{tree}').decode().strip()==tree
 assert sha(archive.read_bytes())=='baaf8186fb8f978e68e51ae4fd634c0df37920c9aea58f0c7d8d2e7d3e77e259'
 with zipfile.ZipFile(archive) as z:
  doc=json.loads(z.read('journeys-other.json')); h=json.loads(z.read('journeys-other-host.json'))
 assert (doc['source'],doc['tree'],doc['run'],doc['attempt'])==(src,tree,'50413293753','1')
 assert doc['nativeExits']==[1] and not doc['blockers'] and doc['frameMatches']==8
 matches=[r for r in doc['rows'] if r['project']=='firefox'];assert len(matches)==1
 row=matches[0]; proposal=build(row,h)
 for label in ('environment','pixels','fields','manifest','runtime'):
  a=copy.deepcopy(row);c=copy.deepcopy(h)
  if label=='environment':a['environmentHash']='0'*64
  if label=='pixels':a['frames'][0]['actualSha256']='0'*64
  if label=='fields':a['differingFields'].append('schedule')
  if label=='manifest':a['referenceSha256']='0'*64
  if label=='runtime':c['runtimeEvidence']=[]
  try:build(a,c)
  except AssertionError:pass
  else:raise AssertionError('accepted '+label)
 return proposal

if __name__=='__main__':
 print(json.dumps(main(),sort_keys=True,indent=2))
