import hashlib, io, json, os, pathlib, re, subprocess, sys, tarfile

SNAP='react-app/e2e/layout/volcano-preservation.spec.ts-snapshots'
SCOPES={'Contact':'named-route-f07688a6603ccb2cfb12','Signup':'named-route-4aca76737b8f900cafe4'}
def require(flag, reason):
    if not flag:
        raise ValueError(reason)
def digest(raw): return hashlib.sha256(raw).hexdigest()
def safe_file(p, limit):
    require(p.is_file() and p.resolve()==p and 0<p.stat().st_size<=limit,'unsafe-or-missing-file')
    return p.read_bytes()
def pack(root, capture, safe, plan, out, run, attempt):
    report=json.loads(safe_file(safe,65536))
    policy=json.loads(safe_file(plan,16384))
    source=policy['source']; tree=policy['tree']
    require(policy['purpose']=='private-review-only-no-approval','bad-review-purpose')
    require(re.fullmatch('[a-f0-9]{40}',source) and re.fullmatch('[a-f0-9]{40}',tree),'bad-source-id')
    require((report['source'],report['tree'],report['run'],report['attempt'])==(source,tree,run,attempt),'wrong-capture-identity')
    require(report['scopeCount']==report['expectedScopes']==2 and report['frameCount']==8 and report['frameMatches']==4
        and report['blockers']==['existing-tolerance-mismatch'] and report['engine']=='chromium' and report['suite']=='volcano','unexpected-result')
    require(subprocess.check_output(['git','-C',str(root),'rev-parse','HEAD','HEAD^{tree}'],text=True).split()==[source,tree],'wrong-checkout')
    pairs=policy['capturePairs']
    require(len(pairs)==2 and {p['case'] for p in pairs}==set(SCOPES) and len(report['rows'])==2,'wrong-review-inventory')
    files={}
    for p in pairs:
        case=p['case']; state=SCOPES[case]; stem='sequence-'+state+'-overview'
        matches=[r for r in report['rows'] if r['state']==state and r['project']=='chromium']
        require(len(matches)==1,'missing-case')
        frames={f['label']:f for f in matches[0]['frames']}
        require(len(matches[0]['frames'])==4 and set(frames)=={'overview','000','001','002'},'missing-frame')
        for k,f in frames.items():
            require(f['match']==(k in ('001','002')),'new-pixel-difference')
            if k in ('overview','000'):
                require(f['approvedSha256']==p['approvedSha256'] and f['actualSha256']==p['observedSha256']
                    and f['geometry']['changedPixels']==p['changedPixels'] and f['geometry']['bounds']==p['bounds'],'changed-review-pixels')
        candidates=list(capture.rglob(stem+'-actual.png'))
        require(len(candidates)==1,'missing-or-duplicate-capture')
        actual=safe_file(candidates[0],6*2**20)
        before=subprocess.check_output(['git','-C',str(root),'show',source+':'+SNAP+'/'+stem+'-chromium-linux.png'])
        require(0<len(before)<=6*2**20 and digest(before)==p['approvedSha256'] and digest(actual)==p['observedSha256'],'image-digest-mismatch')
        for label,raw in [('approved',before),('observed',actual)]:
            require(raw[:8]==bytes.fromhex('89504e470d0a1a0a') and raw[16:24]==bytes.fromhex('0000018600000384'),'unexpected-image-size')
            files[case.lower()+'-'+label+'.png']=raw
    meta=dict(policy,run=run,attempt=attempt)
    files['review.json']=json.dumps(meta,sort_keys=True).encode()
    with out.open('xb') as stream, tarfile.open(fileobj=stream,mode='w') as archive:
        for name,raw in sorted(files.items()):
            member=tarfile.TarInfo(name); member.size=len(raw); member.mode=0o600
            archive.addfile(member,io.BytesIO(raw))
    print('Verified exact image bytes for two review pairs; no reference change or approval.')
if __name__=='__main__':
    try:
        pack(*(pathlib.Path(p).absolute() for p in sys.argv[1:6]),*sys.argv[6:8])
    except (ValueError, OSError, KeyError, subprocess.SubprocessError, IndexError, TypeError) as e:
        known={'unsafe-or-missing-file','bad-review-purpose','bad-source-id','wrong-capture-identity','unexpected-result','wrong-checkout','wrong-review-inventory','missing-case','missing-frame','new-pixel-difference','changed-review-pixels','missing-or-duplicate-capture','image-digest-mismatch','unexpected-image-size'}
        print('::error::Private review evidence refused: '+(str(e) if str(e) in known else 'invalid-or-unreadable-evidence'))
        raise SystemExit(1)
