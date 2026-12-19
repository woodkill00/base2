#!/usr/bin/env python3
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys

S='7029f5b8ea823f53f56b48bdc2985401a4ea6f54'
T='7e722d12e51be117bae501cdfce420f2b3b82945'
D='e14ec23a59d7dda04d0f30555e8a7d2789ac98ac97dd82c04e4aa437424d02b2'
MAX=1024**2
HEX=re.compile(r'[a-f0-9]{64}')
ID=re.compile(r'[1-9][0-9]{0,19}')
EXPECT={
    'journeys': {('firefox','journey-contact-received'):4,('webkit','journey-contact-received'):4},
    'workspace': {('webkit-mobile','workspace-records'):6,('webkit-mobile','workspace-schema'):9,
                  ('webkit-mobile','workspace-exports'):6,('webkit-mobile','workspace-imports'):5},
}
RUNTIME={'architecture':'x64','kernel':'7.0.0-1018-aws','node':'v24.20.0','platform':'linux',
         'runnerImage':'ubuntu24','runnerVersion':'20261129.29.1'}
CAUSES={'sequence-binding','playwright-assertion','sandbox-refused','forced-timeout',
        'inventory-mismatch','native-log-missing','native-log-empty','native-log-unreadable',
        'reference-missing','first-cause-unavailable','none'}

class Invalid(ValueError):
    pass

def require(ok, category):
    if not ok:
        raise Invalid(category)

def unique(pairs):
    d=dict(pairs)
    require(len(d)==len(pairs),'duplicate-json-key')
    return d

def read(path):
    with os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),'rb') as f:
        st=os.fstat(f.fileno())
        require(stat.S_ISREG(st.st_mode) and 0<st.st_size<=MAX,'invalid-receipt-file')
        data=f.read(MAX+1)
    require(len(data)<=MAX,'invalid-receipt-file')
    return json.loads(data,object_pairs_hook=unique)

def hex64(x):
    return isinstance(x,str) and HEX.fullmatch(x) is not None

def join(suite, run, compare, host, native, comparison):
    need=EXPECT[suite]
    require(ID.fullmatch(run) and 0<=native<=255 and 0<=comparison<=255,'invalid-invocation')
    require((compare['source'],compare['tree'],str(compare['run']),str(compare['attempt']))==(S,T,run,'1'),
            'wrong-source-run-or-attempt')
    require(compare['suite']==suite and compare['engine']==('other' if suite=='journeys' else 'webkit'),
            'wrong-comparator-lane')
    require((host['suite'],host['engineGroup'],host['wrapperExit'])==(suite,compare['engine'],native),
            'wrong-host-lane')
    exits=compare['nativeExits']
    require(type(exits) is list and len(exits)==1 and type(exits[0]) is int and exits[0]==native,'native-receipt-disagreement')
    seen={}
    for r in host['runtimeEvidence']:
        key=r['engine'],r['environmentHash']; fields=r['runtimeFields']
        require(key not in seen and key[0] in ('firefox','webkit') and hex64(key[1]),'invalid-runtime-proof-key')
        require({k:fields[k] for k in RUNTIME}==RUNTIME and hex64(fields['fontsHash'])
                and re.fullmatch(r'[0-9]{1,4}(?:\.[0-9]{1,4}){0,3}',fields['browserVersion']),
                'wrong-aws-runtime-proof')
        seen[key]={**RUNTIME,'fontsHash':fields['fontsHash'],'browserVersion':fields['browserVersion']}
    output=[]; used=set(); actu={}
    for row in compare['rows']:
        key=row['project'],row['state']
        require(key in need and key not in actu and len(row['frames'])==need[key],'scope-inventory-mismatch')
        actu[key]=len(row['frames'])
        engine='firefox' if key[0]=='firefox' else 'webkit'
        h=row['environmentHash']; used.add((engine,h))
        require((engine,h) in seen and row['dependencyHash']==D and hex64(row['referenceSha256']),
                'missing-runtime-or-dependency-binding')
        diff=row['differingFields']
        require(diff in ([],['dependencyHash'],['environmentHash'],['dependencyHash','environmentHash']),
                'non-metadata-binding-drift')
        frames=[]; indices=set()
        for f in row['frames']:
            label=f['label']
            require(isinstance(label,str) and re.fullmatch(r'overview|[0-9]{3}',label) and label not in indices and
                    hex64(f['actualSha256']) and hex64(f['approvedSha256']) and type(f['match']) is bool,
                    'invalid-frame-evidence')
            indices.add(label)
            frames.append({k:f[k] for k in ('label','actualSha256','approvedSha256','match')})
        output.append(dict(project=key[0],state=key[1],environmentHash=h,dependencyHash=D,
                           referenceSha256=row['referenceSha256'],runtime=seen[engine,h],differingFields=diff,frames=frames))
    require(used==set(seen) and actu==need and compare['scopeCount']==compare['expectedScopes']==len(need)
            and compare.get('missingScopes', [] if suite=='workspace' else None)==[],'scope-or-runtime-inventory-mismatch')
    total=sum(need.values()); matched=sum(f['match'] for r in output for f in r['frames'])
    require(compare['frameCount']==total and compare['frameMatches']==matched,'frame-count-mismatch')
    cause=host.get('firstObservedCause')
    if cause not in CAUSES:
        cause='first-cause-unavailable'
    if comparison or compare['blockers'] or matched!=total:
        disposition,rc='comparison-failed',4
    elif native==0 and all(not row['differingFields'] for row in output):
        disposition,rc='native-pass',0
    elif native==1 and cause=='sequence-binding' and any(row['differingFields'] for row in output):
        disposition,rc='metadata-only-native-red',3
    else:
        disposition,rc='native-failure-or-proof-disagreement',4
    return dict(status=disposition,suite=suite,provider='aws',source=S,tree=T,run=run,attempt='1',
                scopeCount=len(output),frameCount=total,frameMatches=matched,firstObservedCause=cause,
                nativeExit=native,comparatorExit=comparison,rows=output),rc

def cleanup(checkout, run, suite):
    require(checkout.is_absolute() and checkout.resolve(strict=True)==checkout and checkout.is_dir()
            and ID.fullmatch(run) and suite in EXPECT,'unsafe-cleanup-root')
    root=checkout
    root_device=root.stat().st_dev
    for segment in ('.artifacts','adjacent-native-other',run+'-1',suite):
        root=root/segment
        try:
            st=root.lstat()
        except FileNotFoundError:
            return
        require(stat.S_ISDIR(st.st_mode) and st.st_dev==root_device,'unsafe-cleanup-component')
    for folder, dirs, names in os.walk(root,followlinks=False):
        for n in dirs+names:
            st=(Path(folder)/n).lstat()
            require(st.st_dev==root_device and (stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode)),
                    'unsafe-cleanup-private-entry')
    require(shutil.rmtree.avoids_symlink_attacks,'unsafe-cleanup-platform')
    shutil.rmtree(root)
    require(not os.path.lexists(root),'cleanup-not-verified')

def main():
    cli=argparse.ArgumentParser()
    sub=cli.add_subparsers(dest='mode',required=True)
    j=sub.add_parser('join'); j.add_argument('suite',choices=EXPECT); j.add_argument('run'); j.add_argument('compare',type=Path)
    j.add_argument('host',type=Path); j.add_argument('native',type=int); j.add_argument('comparison',type=int)
    c=sub.add_parser('cleanup'); c.add_argument('checkout',type=Path); c.add_argument('run'); c.add_argument('suite',choices=EXPECT)
    k=sub.add_parser('skip'); k.add_argument('suite',choices=EXPECT)
    k.add_argument('reason',choices=['azure-no-work','unknown-runner','insufficient-cleanup-reserve','setup-blocked'])
    a=cli.parse_args()
    cause='first-cause-unavailable'
    try:
        if a.mode=='join':
            host=read(a.host)
            if (host.get('suite'), host.get('wrapperExit'))==(a.suite,a.native) and isinstance(host.get('firstObservedCause'),str) and host['firstObservedCause'] in CAUSES:
                cause=host['firstObservedCause']
            result,rc=join(a.suite,a.run,read(a.compare),host,a.native,a.comparison)
        elif a.mode=='cleanup':
            cleanup(a.checkout,a.run,a.suite); result,rc={'status':'private-cleanup-verified','suite':a.suite},0
        else:
            result,rc={'status':'not-run','suite':a.suite,'reason':a.reason},0 if a.reason=='azure-no-work' else 2
    except (OSError,ValueError,KeyError,TypeError,RecursionError,AttributeError) as e:
        result,rc={'status':'incomplete','suite':a.suite,'cause':str(e) if isinstance(e,Invalid) else 'missing-or-invalid-evidence'},2
        if a.mode=='join':
            result.update(nativeExit=a.native,comparatorExit=a.comparison,firstObservedCause=cause)
    print(json.dumps(result,sort_keys=True,separators=(',',':')),flush=True)
    return rc

if __name__=='__main__':
    sys.exit(main())
