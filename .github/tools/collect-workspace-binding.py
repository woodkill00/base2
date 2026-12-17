"""Bounded, safe projection of the diagnostic's two exact case receipts."""
from pathlib import Path
import json,os,re,stat,sys
from binding_probe import project

APPROVED='503b42d335a0508fb38b3ae2d143732ddf1c11c7d099bc3a102053d105c60f32'
PREFIX='e2e/workspace/workspace-release.spec.ts-snapshots/sequence-'
STATES=('workspace-records','workspace-schema')
def bounded_read(path, root, limit=1024*1024):
    if not path.resolve().is_relative_to(root) or path.resolve()!=path:
        raise ValueError('unsafe-path')
    if not path.exists(): return None
    if not stat.S_ISREG(path.lstat().st_mode) or path.stat().st_nlink!=1:
        raise ValueError('not-regular')
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,'rb') as fp:
        if not stat.S_ISREG(os.fstat(fp.fileno()).st_mode): raise ValueError('not-regular')
        data=fp.read(limit+1)
    if len(data)>limit:raise ValueError('receipt-limit')
    return data
def all_states(root,out,source,tree,run,attempt):
    rows=[]
    for name in STATES:
        row={'state':name,'receipt':'missing'}
        try:
            locations=[]
            if out.is_dir() and out.resolve()==out:
                case_dirs=list(out.iterdir())
                if len(case_dirs)>32: raise ValueError('case-directory-limit')
                for case in case_dirs:
                    if case.is_dir() and case.resolve()==case:
                        f=case/('sequence-'+name+'.json')
                        if f.exists() or f.is_symlink(): locations.append(f)
            if len(locations)>1: raise ValueError('ambiguous-result')
            if locations:
                raw=bounded_read(locations[0],out)
                old=bounded_read(root/(PREFIX+name+'-env-'+APPROVED+'-chromium-compact-linux.json'),root)
                evidence=project(json.loads(raw),json.loads(old),lambda n:bounded_read(root/n,root),
                                 source,tree,run,attempt)
                known={'state','project','browser','environmentHash','dependencyHash','viewport',
                       'schedule','scrollport','geometry','deviceScaleFactor','direction','theme',
                       'colorScheme','forcedColors','reducedMotion','viewportWidth','viewportHeight',
                       'frameCount','scrollportSelector','geometryVersion','engine','browserVersion',
                       'scenario','renderState','surface','size','route','qualifier','landmark'}
                evidence['differingApprovedFields']=[k if k in known else 'other-binding-field'
                                                     for k in evidence['differingApprovedFields']]
                row.update(evidence,receipt='present')
        except (OSError,ValueError,TypeError,KeyError,AttributeError):
            row['receipt']='unusable'
        rows.append(row)
    return rows
if __name__=='__main__':
    root=Path.cwd().resolve()
    source,tree,run,attempt=sys.argv[1:]
    assert all(re.fullmatch('[a-f0-9]{40}',x) for x in (source,tree))
    assert all(re.fullmatch('[1-9][0-9]{0,19}',x) for x in (run,attempt))
    case=root/'.artifacts/adjacent-required-chromium'/(run+'-'+attempt)/'workspace-compact-diagnostic/case-files'
    print(json.dumps(dict(kind='compact-workspace-binding',run=run,attempt=attempt,
                      source=source,tree=tree,states=all_states(root/'react-app',case,source,tree,run,attempt)),
                      sort_keys=True))
