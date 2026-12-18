"""One scoped proposal from saved evidence, never an approval or a browser replacement."""
import collections
import hashlib
import json
import re
import subprocess
import sys
import zipfile
from pathlib import Path

SOURCE='43ec87c543b741ce3e47207d10df2ceb08b799d9'
TREE='f81eece7d58ef73ceed1887fb92e3e6ac156c276'
DEP='30b3fbf67ae6dce740415bf9e3bc9b227a9216874f4950d0f1958311e6e98372'
RUN='50237081874'
FORMS_RUN='50241077117'
ZIPS={
 'media':'8a1e6609bf459e284817d7982727697e904191ac984de8c6b79c1c6625761d01',
 'adjacent':'efaa29b8857fb20b8611a4cb8211c54e9049b7a33b89e6cfb4c98d11e75c4a73',
 'volcano-two':'d85764649eac63e2ccc96a6f4905bf549c57c8475cfa180ee1be29b218088cb0',
}
SUITES={'journeys':'journeys/public-journeys','volcano':'layout/volcano-preservation',
        'workspace':'workspace/workspace-release','media':'media/media-release'}
COUNTS={'media':35,'journeys':3,'volcano':22,'workspace':20}
FORMS={
 'named-route-f07688a6603ccb2cfb12':('7408933f7ff48a1e86d0b2337f74e85cf2a4c0aba81b03b3f7c2d3dbe19dccca','d0c57404324d4ec0e8be20b52f6bf88f8552f89a6b5902440b9cbc06ff744fe4'),
 'named-route-4aca76737b8f900cafe4':('c378cc9ecc9f3e07a1c67ad85021f60167ab84e8bfa7c0320e04a2a93ed2bca9','b476370cb8eda4495b21b251209ad6965b96877700e247a52803e095ad3027a9')
}
HEX=re.compile('[0-9a-f]{64}')
SAFE=re.compile('[a-z0-9-]{1,100}')
def need(value,reason):
    if not value: raise ValueError(reason)
def sha(b): return hashlib.sha256(b).hexdigest()
def canon(j):
    return json.dumps(j,ensure_ascii=True,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
def git(*args):
    return subprocess.check_output(['git',*args],timeout=15,stderr=subprocess.DEVNULL)
def saved(root,name):
    p=root/(name+'.zip')
    need(p.is_file() and not p.is_symlink() and 0<p.stat().st_size<1024**2
         and sha(p.read_bytes())==ZIPS[name],'archive-digest')
    with zipfile.ZipFile(p) as z:
        files=z.infolist()
        need(1<=len(files)<=18 and len(set(z.namelist()))==len(files),'archive-count')
        need(all(re.fullmatch('[a-z-]+[.]json',f.filename) and 0<f.file_size<=512000 for f in files),'archive-member')
        return {f.filename:json.loads(z.read(f)) for f in files}
def ident(o,run):
    need((o['source'],o['tree'],o['run'],o['attempt'])==(SOURCE,TREE,run,'1'),'proof-identity')
def clip(suite,state,project,env,refhash):
    need(suite in SUITES and SAFE.fullmatch(state) and SAFE.fullmatch(project) and HEX.fullmatch(env),'case-identity')
    root=f'react-app/e2e/{SUITES[suite]}.spec.ts-snapshots/'
    stem=root+'sequence-'+state
    end='-'+project+'-linux.json'
    target=stem+'-env-'+env+end
    oldname=None
    for source in (target,stem+end):
        try: b=git('show',SOURCE+':'+source)
        except subprocess.CalledProcessError: continue
        if sha(b)==refhash:
            oldname=source
            old=json.loads(b)
            break
    need(oldname is not None and old['schemaVersion']==1 and (old['binding']['state'],old['binding']['project'])==(state,project),'exact-prior-manifest')
    return root,target,oldname,old
def changed(old,env):
    return {**old['binding'],'dependencyHash':DEP,'environmentHash':env}
def image_check(root,img,project,expected):
    need(img['name'].endswith('.png') and SAFE.fullmatch(img['name'][:-4]) and HEX.fullmatch(expected),'image-path')
    need(sha(git('show',SOURCE+':'+root+img['name'][:-4]+'-'+project+'-linux.png'))==expected,'committed-image-drift')
def build(root):
    need(git('rev-parse','HEAD','HEAD^{tree}').decode().split()==[SOURCE,TREE],'exact-checkout')
    a=saved(root,'adjacent');v=saved(root,'volcano-two');m=saved(root,'media')
    records=[]; counts=collections.Counter(); seen=set(); replacements=set(); frames=0
    def entry(suite,project,state,provider,run,target,ref,old,binding,images,refhash):
        key=(suite,project,state)
        need(key not in seen,'duplicate-case')
        seen.add(key);counts[suite]+=1
        records.append(dict(suite=suite,project=project,state=state,provider=provider,run=run,
                            target=target,prior=ref,priorSHA256=refhash,manifest={**old,'binding':binding,'images':images}))
    for data,name,suite,provider,run,num in [
      (a,'journeys-chromium','journeys','aws',RUN,1),(a,'journeys-other','journeys','aws',RUN,2),
      (a,'volcano-chromium','volcano','aws',RUN,20),(a,'workspace-chromium','workspace','aws',RUN,20),
      (v,'volcano-chromium','volcano','azure',FORMS_RUN,2)]:
        s=data[name+'.json']; h=data[name+'-host.json']; ident(s,run)
        kernel={'aws':'7.0.0-1018-aws','azure':'7.0.0-1020-azure'}[provider]
        need(s['suite']==suite and s['scopeCount']==len(s['rows'])==num and s['frameMatches']==s['frameCount'],'incomplete-capture')
        need(s['blockers']==(['frame-digest-or-budget','incomplete-required-scope-count']
                            if suite=='volcano' and provider=='aws' else []),'unexpected-blocker')
        proofs={x['environmentHash']:x for x in h['runtimeEvidence']}
        for r in s['rows']:
            project,state,env=[r[k] for k in ('project','state','environmentHash')]
            rt=proofs[env]
            need(r['suite']==suite and r['dependencyHash']==DEP and rt['engine']==project.split('-')[0]
                 and rt['runtimeFields']['kernel']==kernel and rt['runtimeFields']['runnerImage']=='ubuntu24'
                 and rt['runtimeFields']['runnerVersion']=='20261129.29.1','runtime-profile')
            dest,target,ref,old=clip(suite,state,project,env,r['referenceSha256'])
            bind=changed(old,env)
            diff=sorted(k for k in bind if bind[k]!=old['binding'][k])
            need(diff==r['differingFields'],'binding-drift')
            images=[]
            need(len(old['images'])==len(r['frames']) and len(r['frames'])>0,'frame-count')
            frames+=len(r['frames'])
            for img,f in zip(old['images'],r['frames']):
                expected=f['approvedSha256']; previous=img['sha256']; label=f['label']
                need(img['name']==f'sequence-{state}-{label}.png' and f['match'] is True,'frame-verdict')
                if expected!=previous:
                    need(run==FORMS_RUN and project=='chromium' and label in ('overview','000')
                         and (previous,expected)==FORMS.get(state)
                         and f['historicalManifestFrameSha256']==previous and f['actualSha256']==expected,
                         'unapproved-replacement')
                    replacements.add((state,label))
                image_check(dest,img,project,expected)
                images.append({**img,'sha256':expected})
            entry(suite,project,state,provider,run,target,ref,old,bind,images,r['referenceSha256'])
    b=m['bindings.json']; proof=m['sequence-summary.json']; ident(b,RUN)
    need((b['counts'],b['invalid'],b['unavailable'],b['truncated'])==({'binding-fields-changed':35},0,0,False),
         'media-binding-inventory')
    need((proof['scopeCount'],proof['passedFrames'],proof['failedFrames'],proof['usedApproved003'])==(35,141,0,1)
         and proof['sandbox']['renderer']['seccomp']==2 and proof['sandbox']['exactBrowserProcess'] is True,
         'media-frame-or-sandbox-proof')
    still=m['library-still-summary.json']['rows']
    need(len(still)==len({r['project'] for r in still})==12 and all(r['result']=='pixels-match-diagnostic' for r in still),
         'media-still-proof')
    scopes={x['scope']:x for x in proof['scopeResults']}
    need(len(scopes)==len(b['bindings'])==35,'media-scope-count')
    for r in b['bindings']:
        pr,st,env=[r[k] for k in ('project','caseId','environmentHash')]
        dest,target,ref,old=clip('media',st,pr,env,r['referenceManifestSha256'])
        bind=changed(old,env); v=scopes.pop(pr+'/'+st)
        need(ref=='react-app/'+r['reference'] and r['dependencyHash']==DEP and sha(canon(bind))==r['actualBindingSha256']
             and sorted(k for k in bind if bind[k]!=old['binding'][k])==r['differingFields']
             and sha(canon(bind['schedule']))==r['scheduleSha256'],'media-binding-drift')
        need(v['total']==v['passed']==len(old['images'])==len(r['frames']) and not v['failed'] and not v.get('blocked'),
             'media-case-proof')
        for img,f in zip(old['images'],r['frames']):
            need(img['name']==f"sequence-{st}-{f['label']}.png",'media-frame-identity')
            image_check(dest,img,pr,img['sha256'])
        frames+=v['total']
        entry('media',pr,st,'azure',RUN,target,ref,old,bind,old['images'],r['referenceManifestSha256'])
    need(counts==COUNTS and not scopes and len(replacements)==4 and frames==411,'complete-bundle-inventory')
    return dict(schemaVersion=1,source=SOURCE,tree=TREE,dependencyHash=DEP,
                archives=ZIPS,requiresOwnerApproval=True,counts=COUNTS,
                candidateSequenceFrames=frames,previouslyApprovedFormFrames=4,additionalImagesChanged=0,
                records=sorted(records,key=lambda r:(r['suite'],r['project'],r['state'])))
def main():
    mode,root,dst=sys.argv[1:]
    data=build(Path(root)); raw=canon(data)+b'\n'
    path=Path(dst)
    if mode=='--prepare':
        with path.open('xb') as f: f.write(raw)
    elif mode=='--verify':
        need(path.read_bytes()==raw,'proposal-diverged')
    else: raise ValueError('mode')
    print(json.dumps({k:data[k] for k in ('counts','candidateSequenceFrames','previouslyApprovedFormFrames','additionalImagesChanged')}
                     |{'proposalSHA256':sha(raw)},sort_keys=True))
if __name__=='__main__':
    try: main()
    except ValueError as e:
        print('::error::Metadata bundle rejected: '+str(e),file=sys.stderr)
        raise SystemExit(2)
    except (KeyError,OSError,TypeError,subprocess.SubprocessError,zipfile.BadZipFile):
        print('::error::Metadata bundle rejected: malformed-or-missing-evidence',file=sys.stderr)
        raise SystemExit(2)
