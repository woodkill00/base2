"""Review previously captured visual metadata without admitting references."""
import collections,hashlib,json,pathlib,re,subprocess,sys,zipfile

SHA='1c7ac0c624a56943db5f27324bc9be5e7e2088ed'
TREE='99fa491ea81e633e170a39934b7981a6e0b74039'
RUN='49990697266'
DEP='7324a51bb803bfa5439a6256e52179dc101b4a301de98f40602da957c2789e2f'
COUNTS={'media':35,'journeys':3,'volcano':22,'workspace':24}
FORM={('named-route-f07688a6603ccb2cfb12','overview'),('named-route-f07688a6603ccb2cfb12','000'),
      ('named-route-4aca76737b8f900cafe4','overview'),('named-route-4aca76737b8f900cafe4','000')}
def require(x,message):
    if not x: raise ValueError(message)
def sha(raw): return hashlib.sha256(raw).hexdigest()
def canon(o): return json.dumps(o,ensure_ascii=True,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
def git(*a): return subprocess.check_output(['git',*a],stderr=subprocess.DEVNULL)
def zipjson(path,digest):
    require(sha(path.read_bytes())==digest,'archive-hash')
    with zipfile.ZipFile(path) as z:
      entries=z.infolist()
      require(1<=len(entries)<=20 and len(entries)==len(set(z.namelist())),'archive-inventory')
      for f in entries:
        require(re.fullmatch('[a-z-]+[.]json',f.filename) and 0<f.file_size<=512000,'unsafe-archive-member')
      return {f.filename:json.loads(z.read(f)) for f in entries}
def verify(root):
    raw=(root/'proposal.json').read_bytes(); p=json.loads(raw)
    require(len(raw)<=1024**2 and raw==canon(p)+b'\n','proposal-format')
    require((p['source'],p['tree'],p['currentRun'],p['dependencyHash'],p['approved'],p['requiresProtectedOwnerApproval'])==(SHA,TREE,RUN,DEP,False,True),'proposal-identity')
    require(git('rev-parse','HEAD','HEAD^{tree}').decode().split()==[SHA,TREE],'checkout-identity')
    m=zipjson(root/'media.zip','52572b41537f6e364a926b46c7cf2918fde178fff8e9f79271583fb0d7454fe7')
    a=zipjson(root/'adjacent.zip','269a2f758cf2f274971ca9bba07fa95df1d95c58cbfcb02512f62873b32bb6a2')
    mb=m['bindings.json']; ms=m['sequence-summary.json']
    require((mb['source'],mb['tree'],mb['run'],mb['attempt'],mb['counts'],mb['invalid'],mb['unavailable'],mb['truncated'])==(SHA,TREE,RUN,'1',{'dependency-fingerprint-changed':35},0,0,False),'media-proof')
    require((ms['scopeCount'],ms['passedFrames'],ms['failedFrames'],ms['usedApproved003'])==(35,141,0,1),'media-pixels')
    still=m['library-still-summary.json']['rows']
    require(len(still)==12 and len({r['project'] for r in still})==12 and all(r['result']=='pixels-match-diagnostic' for r in still),'media-stills')
    media={(r['project'],r['caseId']):r for r in mb['bindings']}
    msrows={r['scope']:r for r in ms['scopeResults']}
    require(len(media)==len(msrows)==35,'media-inventory')
    other={}
    for key in ('journeys-chromium','journeys-other','volcano-chromium','workspace-chromium','workspace-other'):
      o=a[key+'.json']
      require((o['source'],o['tree'],o['run'],o['attempt'])==(SHA,TREE,RUN,'1') and o['scopeCount']==o['expectedScopes']==len(o['rows']),'adjacent-proof')
      for row in o['rows']:
        k=(row['suite'],row['project'],row['state'])
        require(k not in other,'duplicate-adjacent-scope');other[k]=row
    wk=p['priorWebKitProof'];pre=json.loads(wk['serializedPreimage'])
    require((wk['run'],wk['job'],pre['runtime']['browserVersion'],pre['runtime']['kernel'])==('47258675270','144792385059','26.0','7.0.0-1020-azure') and sha(wk['serializedPreimage'].encode())==wk['environmentHash'],'webkit-history-proof')
    seen=set();changes=set();counts=collections.Counter();frame_count=0;webkit=0
    for row in p['scopes']:
      suite,pr,st=(row[k] for k in ('suite','project','state'))
      k=(suite,pr,st)
      require(k not in seen and row['scopeStatus']=='unsigned' and re.fullmatch(r'react-app/e2e/[a-z/-]+[.]spec[.]ts-snapshots/sequence-[a-z0-9-]+[.]json',row['priorPath']),'scope-identity')
      seen.add(k);counts[suite]+=1
      buf=git('show',SHA+':'+row['priorPath']);old=json.loads(buf)
      require(sha(buf)==row['priorManifestSHA256'] and old['binding']['state']==st and old['binding']['project']==pr,'prior-manifest')
      b=row['binding']
      require(set(old['binding'])==set(b) and b['dependencyHash']==DEP and all(b[x]==v for x,v in old['binding'].items() if x not in {'dependencyHash','environmentHash'}),'non-metadata-drift')
      require(len(old['images'])==len(row['images']) and [x['name'] for x in row['images']]==[x['name'] for x in old['images']],'frame-inventory')
      frame_count+=len(row['images'])
      if suite=='media':
        n=media.pop((pr,st));v=msrows.pop(pr+'/'+st)
        require(n['referenceManifestSha256']==sha(buf) and n['actualBindingSha256']==sha(canon(b)) and n['scheduleSha256']==sha(canon(b['schedule'])) and n['environmentHash']==b['environmentHash'],'media-binding')
        require(v['total']==v['passed']==len(row['images']) and not v['failed'] and not v.get('blocked') and row['images']==old['images'] and row['changedFrames']==[],'media-images')
        continue
      n=other.pop(k)
      require(n['referenceSha256']==sha(buf) and b['environmentHash']==n['environmentHash'] and b['dependencyHash']==n['dependencyHash'] and len(n['frames'])==len(row['images']),'adjacent-binding')
      used=[]
      for prev,img,f in zip(old['images'],row['images'],n['frames']):
        require(prev['sha256']==f['approvedSha256'] and img['name']==f"sequence-{st}-{f['label']}.png",'adjacent-frame')
        if f['match']:
          require(img==prev,'unauthorized-image-replacement')
        else:
          tag=(st,f['label'])
          require(suite=='volcano' and tag in FORM and tag not in changes and f['ownerApprovedExactReplacementMatch'] is True and img['sha256']==f['actualSha256'],'unapproved-form-replacement')
          changes.add(tag);used.append(f['label'])
      require(used==row['changedFrames'],'changed-frame-inventory')
      if pr=='webkit-mobile':
        require(suite=='workspace' and b['environmentHash']==wk['environmentHash'] and n['differingFields']==['dependencyHash'],'webkit-binding')
        webkit+=1
    require(counts==COUNTS and changes==FORM and frame_count==437 and webkit==4 and not media and not msrows and not other,'total-inventory')
    print(json.dumps({'kind':'validated-metadata-proposal','bundleSHA256':sha(raw),'scopes':84,'sequenceFrames':437,'stills':12,'previouslyApprovedFormFrames':4,'source':SHA,'tree':TREE,'sourceRun':RUN},sort_keys=True),flush=True)
if __name__=='__main__':
    try: verify(pathlib.Path(sys.argv[1]))
    except (ValueError,KeyError,TypeError,IndexError,OSError,zipfile.BadZipFile,subprocess.SubprocessError) as e:
      reason=str(e)
      print('::error::Review evidence rejected: '+(reason if re.fullmatch('[a-z-]{1,56}',reason) else 'invalid-evidence'),flush=True)
      raise SystemExit(1)
