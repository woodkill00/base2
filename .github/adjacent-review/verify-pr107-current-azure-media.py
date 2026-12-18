"""Bind the already-approved exact 003 pixels to the observed current Azure identity."""
from pathlib import Path
import hashlib,json,subprocess,sys,zipfile
SOURCE='43ec87c543b741ce3e47207d10df2ceb08b799d9'
TREE='f81eece7d58ef73ceed1887fb92e3e6ac156c276'
CAPTURE=50237081874
ARCHIVE='8a1e6609bf459e284817d7982727697e904191ac984de8c6b79c1c6625761d01'
BATCH='e8e5141b53b05efd638d009752f525d9311be8767cd38015bdb52d8a6e97e455'
ENV='bdb14c0c0acc598e9ae42285343bdd4b03e1a490fe1dbb5a8c485812f531dcb6'
KNOWN='78bc1e4fa7986e5957511b686e69a5f6026a33cbae1fe6d98fdf7a8d83580191'
LEGACY='f41ab4b26180e4779da41e8b9222c8e166d95641942d5c808e1985fb7c6e2545'
LOGICAL='sequence-media-library-003'
BASE='react-app/e2e/media/media-release.spec.ts-snapshots/'
OLD_IMAGE=BASE+LOGICAL+'-env-0d2f512329866f9103708b159cc1ee2c554881b39385864fd2b204ef3cffc2e6-chromium-landscape-touch-linux.png'

def sha(b):return hashlib.sha256(b).hexdigest()
def canon(v):return json.dumps(v,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
def git(*a):return subprocess.check_output(['git',*a],stderr=subprocess.DEVNULL,timeout=12)
def need(ok,reason):
    if not ok:raise ValueError(reason)

def build(archive,proposal):
    need(git('rev-parse','HEAD','HEAD^{tree}').decode().split()==[SOURCE,TREE],'exact-checkout')
    need(0<archive.stat().st_size<1024**2 and not archive.is_symlink() and sha(archive.read_bytes())==ARCHIVE,'archive-digest')
    need(0<proposal.stat().st_size<1024**2 and not proposal.is_symlink() and sha(proposal.read_bytes())==BATCH,'approved-batch-digest')
    batch=json.loads(proposal.read_bytes())
    with zipfile.ZipFile(archive) as z:
        names={'bindings.json','collector-status.json','first-native.json','frontend-npm.json','library-still-summary.json','sequence-summary.json'}
        need(len(z.infolist())==len(names) and set(z.namelist())==names and all(0<x.file_size<512000 for x in z.infolist()),'artifact-inventory')
        pixel=z.read('sequence-summary.json');proof=json.loads(pixel);b=json.loads(z.read('bindings.json'))
        stills=json.loads(z.read('library-still-summary.json'))['rows']
    need((b['source'],b['tree'],b['run'],b['attempt'],b['invalid'],b['unavailable'],b['truncated'])==(SOURCE,TREE,str(CAPTURE),'1',0,0,False),'capture-identity')
    need((proof['scopeCount'],proof['passedFrames'],proof['failedFrames'],proof['usedApproved003'])==(35,141,0,1)
         and proof['sandbox']['exactBrowserProcess'] and proof['sandbox']['renderer']['seccomp']==2,'scope-pixel-sandbox')
    need(len(stills)==12 and len({q['project'] for q in stills})==12 and all(x['result']=='pixels-match-diagnostic' for x in stills),'library-still-proof')
    need(sha(git('show',SOURCE+':'+OLD_IMAGE))==KNOWN,'reviewed-image-digest')
    ident={'sourceCommit':SOURCE,'sourceTree':TREE,'runId':str(CAPTURE),'attempt':'1'}
    by={(r['project'],r['caseId']):r for r in b['bindings']};need(len(by)==35,'binding-scope-count')
    rows=[];exact=0
    for r in batch['records']:
        if r['suite']!='media':continue
        need(r['provider']=='azure' and r['run']==str(CAPTURE),'cross-provider-batch')
        m=r['manifest'];binding=m['binding'];images=m['images'];p=binding['project'];state=binding['state']
        rr=by.pop((p,state))
        need(sha(canon(binding))==rr['actualBindingSha256'] and binding['environmentHash']==rr['environmentHash'],'binding-proof')
        legacy=BASE+f'sequence-{state}-{p}-linux.json'
        orig=git('show',SOURCE+':'+legacy);old=json.loads(orig)
        need(sha(orig)==r['priorSHA256'] and images==old['images'],'prior-image-inventory')
        logical=[];changed=[]
        for img,f in zip(images,rr['frames'],strict=True):
            name=img['name']
            need(name==f"sequence-{state}-{f['label']}.png",'exact-frame')
            if (p,state,f['label'])==('chromium-landscape-touch','media-library','003'):
                need(binding['environmentHash']==ENV and img['sha256']==LEGACY and f['actualSha256']==KNOWN,'precise-003-scope')
                logical.append({**img,'sha256':KNOWN});changed.append('003');exact+=1
            else:
                logical.append(img)
        rows.append(dict(approvalRequired=True,kind='unsigned-media-reference-proposal',binding=binding,
                         bindingSha256=sha(canon(binding)),images=logical,imagesSha256=sha(canon(logical)),
                         candidateSource=ident,priorManifestSha256=sha(orig),changedFrames=changed,project=p,state=state))
    need(not by and exact==1 and len(rows)==35 and sum(len(x['images']) for x in rows)==141,'complete-azure-scope')
    # The projection includes source identity and is consumed only after protected owner review.
    bundle=dict(kind='unsigned-media-review-bundle',approvalRequired=True,scopeCount=35,frameCount=141,source=ident,
                archiveSha256=ARCHIVE,checkedPixelSummarySha256=sha(pixel),records=rows)
    return canon(bundle)

if __name__=='__main__':
    try:
        mode,z,p,dst=sys.argv[1:];raw=build(Path(z),Path(p));out=Path(dst)
        if mode=='--prepare':
            with out.open('xb') as f:f.write(raw)
        elif mode=='--verify':need(out.read_bytes()==raw,'proposal-diverged')
        else:raise ValueError('mode')
        print(json.dumps({'provider':'azure','scopes':35,'scrollFrames':141,'libraryStills':12,
                          'previouslyApprovedScopedImageCopies':1,'proposalSHA256':sha(raw)},sort_keys=True))
    except ValueError as e:
        print('::error::Azure Media review refused: '+str(e),file=sys.stderr);raise SystemExit(2)
    except (TypeError,KeyError,OSError,subprocess.SubprocessError,zipfile.BadZipFile):
        print('::error::Azure Media review refused: malformed-or-missing-evidence',file=sys.stderr);raise SystemExit(2)
