"""Prepare or verify dependency-only metadata from one approved Azure capture."""
from pathlib import Path
import hashlib
import json
import subprocess
import sys
import zipfile

SOURCE = '43ec87c543b741ce3e47207d10df2ceb08b799d9'
TREE = 'f81eece7d58ef73ceed1887fb92e3e6ac156c276'
RUN = '50247853405'
ARCHIVE_SHA = '6cc1dd35188cf7e2af2de8c5b7fe8e332f9100f395e0c97ac5a0773431a8fede'
ENV = '24b8887945226fb0fa876016008d917aee139a184836a32f9205bac612e66197'
OLD_DEP = '7324a51bb803bfa5439a6256e52179dc101b4a301de98f40602da957c2789e2f'
DEP = '30b3fbf67ae6dce740415bf9e3bc9b227a9216874f4950d0f1958311e6e98372'
COUNTS = {'workspace-records':6,'workspace-schema':9,'workspace-exports':6,'workspace-imports':5}
REF = 'react-app/e2e/workspace/workspace-release.spec.ts-snapshots/'
PROFILE = {'architecture':'x64','browserVersion':'26.0',
           'fontsHash':'412380f8c3c4e1c6534e03ae8d96752b8cbbae3dc899f8a0c37ab5a093265c44',
           'kernel':'7.0.0-1020-azure','node':'v24.20.0','platform':'linux',
           'runnerImage':'ubuntu24','runnerVersion':'20261129.29.1'}

def need(value, reason):
    if not value:
        raise ValueError(reason)

def sha(data):
    return hashlib.sha256(data).hexdigest()

def git(*args):
    return subprocess.check_output(['git',*args],timeout=12,stderr=subprocess.DEVNULL)

def build(path):
    need(git('rev-parse','HEAD','HEAD^{tree}').decode().split()==[SOURCE,TREE],'checkout-identity')
    need(path.is_file() and not path.is_symlink() and 0<path.stat().st_size<100000
         and sha(path.read_bytes())==ARCHIVE_SHA,'exact-archive-digest')
    files={'binding.json','frontend-npm.json','route.json','workspace-webkit-host.json','workspace-webkit.json'}
    with zipfile.ZipFile(path) as z:
        need(len(z.infolist())==len(files) and set(z.namelist())==files
             and all(0<i.file_size<=100000 for i in z.infolist()),'archive-inventory')
        o={key:json.loads(z.read(key)) for key in files}
    b=o['binding.json'];h=o['workspace-webkit-host.json'];s=o['workspace-webkit.json']
    need(o['route.json']=={'provider':'azure','stage':'visual-runner-preflight','status':'ready','tasks':['webkit-workspace']},
         'wrong-route')
    need(b=={'provider':'azure','stage':'webkit-runtime-binding','status':'complete','matchedFrames':26,'missingRuntimeBindings':0},
         'incomplete-runtime-join')
    need(h['runtimeEvidence']==[{'engine':'webkit','environmentHash':ENV,'runtimeFields':PROFILE}]
         and h['firstObservedCause']=='sequence-binding' and h['wrapperExit']==1,'wrong-runtime-proof')
    need((s['source'],s['tree'],s['run'],s['attempt'],s['suite'],s['engine'],s['blockers'],s['nativeExits'])==
         (SOURCE,TREE,RUN,'1','workspace','webkit',[],[1]),'wrong-source-proof')
    need((s['scopeCount'],s['expectedScopes'],s['frameMatches'],s['frameCount'])==(4,4,26,26),'wrong-counts')
    need(len(s['rows'])==4 and {r['state'] for r in s['rows']}==set(COUNTS),'wrong-scope')
    result=[]
    for r in sorted(s['rows'],key=lambda row: row['state']):
        state=r['state']
        need((r['project'],r['environmentHash'],r['dependencyHash'],r['differingFields'])==
             ('webkit-mobile',ENV,DEP,['dependencyHash']),'non-dependency-drift')
        rel=f'{REF}sequence-{state}-env-{ENV}-webkit-mobile-linux.json'
        raw=git('show',f'{SOURCE}:{rel}')
        old=json.loads(raw)
        need(sha(raw)==r['referenceSha256'] and old['binding']['dependencyHash']==OLD_DEP
             and old['binding']['environmentHash']==ENV and old['binding']['project']=='webkit-mobile'
             and old['binding']['state']==state,'prior-manifest')
        need(len(old['images'])==len(r['frames'])==COUNTS[state],'wrong-images')
        for img,frame in zip(old['images'],r['frames']):
            expected=f"sequence-{state}-{frame['label']}.png"
            need(img['name']==expected and frame['match'] is True
                 and img['sha256']==frame['approvedSha256']==frame['actualSha256'],'pixel-drift')
            image=git('show',f"{SOURCE}:{REF}{expected[:-4]}-webkit-mobile-linux.png")
            need(sha(image)==img['sha256'],'committed-image-mismatch')
        new={**old,'binding':{**old['binding'],'dependencyHash':DEP}}
        result.append({'path':rel,'priorSHA256':sha(raw),'manifest':new})
    return (json.dumps({'schemaVersion':1,'source':SOURCE,'tree':TREE,'evidenceRun':RUN,
                        'archiveSHA256':ARCHIVE_SHA,'provider':'azure','requiresOwnerApproval':True,
                        'referenceChanges':result},sort_keys=True,separators=(',',':'))+'\n').encode()

def main():
    mode, archive, proposal=sys.argv[1:]
    result=build(Path(archive))
    p=Path(proposal)
    if mode=='--prepare':
        with p.open('xb') as f:
            f.write(result)
    elif mode=='--verify':
        need(p.read_bytes()==result,'proposal-does-not-match-evidence')
    else:
        raise ValueError('unknown-mode')
    print(json.dumps({'status':'validated','provider':'azure','scopes':4,'identicalFrames':26,
                      'imagesChanged':0,'proposalSHA256':sha(result)},sort_keys=True))

if __name__=='__main__':
    try:
        main()
    except ValueError as e:
        print('::error::WebKit metadata review rejected: '+str(e),file=sys.stderr)
        raise SystemExit(2)
    except (KeyError,OSError,TypeError,subprocess.SubprocessError,zipfile.BadZipFile):
        print('::error::WebKit metadata review rejected: invalid-evidence',file=sys.stderr)
        raise SystemExit(2)
