"""Validate an AWS-only Media reference proposal from the owner-approved capture."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import zipfile

SOURCE='43ec87c543b741ce3e47207d10df2ceb08b799d9'
TREE='f81eece7d58ef73ceed1887fb92e3e6ac156c276'
RUN='50262485513'
ARCHIVE='d06d614aaff72b968da4cda3ccf11ca139a469436017c8e2b579051fcd89c537'
DEP='30b3fbf67ae6dce740415bf9e3bc9b227a9216874f4950d0f1958311e6e98372'
ROOT='react-app/e2e/media/media-release.spec.ts-snapshots/'
PROFILE={'architecture':'x64','browserVersion':'159.0.8154.58','kernel':'7.0.0-1018-aws',
         'node':'v24.20.0','platform':'linux','runnerImage':'ubuntu24','runnerVersion':'20261129.29.1'}
FILES={'frontend-npm.json','first-native.json','all-media-still-summary.json','sequence-summary.json',
       'bindings.json','collector-status.json','runtime.json','catalog-evidence.json'}
HEX=re.compile('[0-9a-f]{64}')
SLUG=re.compile('[a-z0-9-]{1,100}')
def sha(b):return hashlib.sha256(b).hexdigest()
def canon(j):return json.dumps(j,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
def git(*args):return subprocess.check_output(['git',*args],timeout=12,stderr=subprocess.DEVNULL)
def need(condition,reason):
    if not condition:raise ValueError(reason)

def build(archive):
    need(git('rev-parse','HEAD','HEAD^{tree}').decode().split()==[SOURCE,TREE],'checkout-identity')
    need(archive.is_file() and not archive.is_symlink() and 0<archive.stat().st_size<1024**2
         and sha(archive.read_bytes())==ARCHIVE,'wrong-archive')
    with zipfile.ZipFile(archive) as z:
        need(len(z.infolist())==len(FILES) and set(z.namelist())==FILES
             and all(0<i.file_size<100000 for i in z.infolist()),'wrong-archive-inventory')
        p={n:json.loads(z.read(n)) for n in FILES}
    r,b,q,s,c,f=(p[n+'.json'] for n in ('runtime','bindings','sequence-summary',
                                         'all-media-still-summary','collector-status','catalog-evidence'))
    need((b['source'],b['tree'],b['run'],b['attempt'],b['counts'],b['invalid'],b['unavailable'],b['truncated'])==
         (SOURCE,TREE,RUN,'1',{'dependency-fingerprint-changed':35},0,0,False),'source-proof')
    need(r['runtime']==PROFILE and r['verifiedMarkers']>=r['environmentHashCount']>0 and len(r['fontHashes'])==1
         and HEX.fullmatch(r['fontHashes'][0]),'runtime-profile')
    hashes=set(r['environmentHashes'])
    need(len(hashes)==r['environmentHashCount']==len(r['environmentHashes']) and all(HEX.fullmatch(h) for h in hashes),'runtime-hashes')
    need(f=={'actualKernel':PROFILE['kernel'],'runtimeJoinedScopes':35,'sequenceMatchedFrames':141,
             'source':SOURCE,'tree':TREE,'stage':'current-media-catalog-capture','stillRows':24},'runtime-join')
    need(c=={'nativeWrapperExit':1,'firstErrorCollectorExit':0,'independentStillCollectorExit':0,
             'sequenceBindingCollectorExit':0,'sequenceComparisonExit':0},'capture-collector-status')
    need((q['nativeExit'],q['scopeCount'],q['passedFrames'],q['failedFrames'],q['usedApproved003'])==(1,35,141,0,1)
         and q['sandbox']['exactBrowserProcess'] is True and q['sandbox']['renderer']['seccomp']==2
         and q['sandbox']['renderer']['uid']>0 and q['sandbox']['renderer']['ns']>=2,'sandbox-or-sequence')
    groups={'library':12,'detail':6,'picker':6}
    need({k:sum(x['kind']==k for x in s['rows']) for k in groups}==groups and s['matched']==s['expected']==24 and len(s['rows'])==24 and len({(x['kind'],x['project']) for x in s['rows']})==24
         and all(x['result']=='pixels-match-diagnostic' and x['expected']==x['actual'] for x in s['rows']),'still-proof')
    scopes={x['scope']:x for x in q['scopeResults']}; records=[]
    need(len(scopes)==len(b['bindings'])==35,'scope-inventory')
    for row in b['bindings']:
        project,state,environment=(row[k] for k in ('project','caseId','environmentHash'))
        need(SLUG.fullmatch(project) and SLUG.fullmatch(state) and environment in hashes,'scope-binding')
        base=ROOT+f'sequence-{state}-env-{environment}-{project}-linux.json'
        need('react-app/'+row['reference']==base,'unexpected-reference-path')
        raw=git('show',SOURCE+':'+base);old=json.loads(raw)
        need(sha(raw)==row['referenceManifestSha256'] and old['binding']['environmentHash']==environment
             and old['binding']['project']==project and old['binding']['state']==state,'prior-binding')
        binding={**old['binding'],'dependencyHash':DEP}
        need(row['differingFields']==['dependencyHash'] and row['dependencyHash']==DEP
             and sha(canon(binding))==row['actualBindingSha256']
             and sha(canon(binding['schedule']))==row['scheduleSha256'],'new-binding')
        saved=scopes.pop(project+'/'+state)
        need(saved['total']==saved['passed']==len(old['images'])==len(row['frames'])
             and not saved['failed'] and not saved.get('blocked'),'frame-verdict')
        for image,frame in zip(old['images'],row['frames']):
            need(image['name']==f"sequence-{state}-{frame['label']}.png"
                 and SLUG.fullmatch(image['name'][:-4]) and HEX.fullmatch(image['sha256']),'image-identity')
            stem=image['name'][:-4]
            if (project,state,frame['label'],environment)==(
                    'chromium-landscape-touch','media-library','003',
                    '0deb25b49b199656e445ff35084bc0cde3020d2367345666d61f4bebf7a16275'):
                need(image['sha256']==frame['actualSha256']=='78bc1e4fa7986e5957511b686e69a5f6026a33cbae1fe6d98fdf7a8d83580191',
                     'approved-landscape-003')
                stem+='-env-'+environment
            path=ROOT+stem+'-'+project+'-linux.png'
            need(sha(git('show',SOURCE+':'+path))==image['sha256'],'reference-image-drift')
        records.append({'path':base,'priorSHA256':sha(raw),'manifest':{**old,'binding':binding}})
    need(not scopes and len({r['path'] for r in records})==35,'scope-complete')
    return {'schemaVersion':1,'kind':'current-aws-media-metadata-only','candidateCommit':SOURCE,'candidateTree':TREE,
            'evidenceRunId':int(RUN),'evidenceAttempt':1,'evidenceJobId':155034357824,'artifactSHA256':ARCHIVE,
            'profile':PROFILE,'requiresOwnerApproval':True,'records':sorted(records,key=lambda r:r['path'])}

if __name__=='__main__':
    try:
        mode,z,name=sys.argv[1:];p=build(Path(z));data=canon(p)+b'\n';destination=Path(name)
        if mode=='--prepare':
            with destination.open('xb') as fh:fh.write(data)
        elif mode=='--verify':need(destination.read_bytes()==data,'proposal-diverged')
        else:raise ValueError('invalid-mode')
        print(json.dumps({'provider':'aws','scopes':35,'stills':24,'frames':141,'proposalSHA256':sha(data)},sort_keys=True))
    except ValueError as e:
        print('::error::AWS Media review refused: '+str(e),file=sys.stderr)
        raise SystemExit(2)
    except (OSError,KeyError,TypeError,subprocess.SubprocessError,zipfile.BadZipFile):
        print('::error::AWS Media review refused: malformed-or-missing-evidence',file=sys.stderr)
        raise SystemExit(2)
