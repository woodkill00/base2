"""Prepare only unsigned metadata from exact verified capture archives."""
import argparse, hashlib, json, re, subprocess, zipfile
from pathlib import Path
from scripts.python.media_reference_paths import (
    PROJECT, STATE, LOGICAL_003, LEGACY_003, APPROVED_003, expected_media_frame_name,
)
REQUIRED={"bindings.json","sequence-summary.json","library-still-summary.json",
          "first-native.json","collector-status.json","frontend-npm.json"}
DIR=Path("react-app/e2e/media/media-release.spec.ts-snapshots")
HEX40=re.compile("[a-f0-9]{40}")
HEX64=re.compile("[a-f0-9]{64}")
SAFE=re.compile("[a-z0-9-]{1,60}")
sha=lambda x:hashlib.sha256(x).hexdigest()
canon=lambda x:json.dumps(x,sort_keys=True,separators=(",",":"),ensure_ascii=True,allow_nan=False).encode()

def need(ok,stage):
    if not ok: raise ValueError(stage)

def unpack(path,digest):
    need(bool(HEX64.fullmatch(digest)) and path.stat().st_size<=4*1024*1024,"archive-size-or-id")
    raw=path.read_bytes();need(sha(raw)==digest,"archive-digest-mismatch")
    import io
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        entries=z.infolist()
        need(len(entries)==len(REQUIRED) and set(z.namelist())==REQUIRED,"archive-exact-file-inventory")
        need(all(0 < i.file_size <= 2*1024*1024 for i in entries),"archive-entry-size")
        return {i.filename:json.loads(z.read(i)) for i in entries}

def project(data,source,tree,run,dep,archive_digest):
    git=lambda *v:subprocess.check_output(["git",*v],stderr=subprocess.DEVNULL,timeout=15)
    need(bool(HEX40.fullmatch(source) and HEX40.fullmatch(tree) and HEX64.fullmatch(dep)) and run>0,"source-format")
    need(git("rev-parse",source+"^{tree}").decode().strip()==tree,"source-tree")
    bindings=data["bindings.json"]; scroll=data["sequence-summary.json"]; still=data["library-still-summary.json"]; first=data["first-native.json"]
    need((bindings["source"],bindings["tree"],str(bindings["run"]),str(bindings["attempt"]))==(source,tree,str(run),"1")
         and not bindings["truncated"] and bindings["invalid"]==bindings["unavailable"]==0,"capture-binding")
    need((first["sourceCommit"],first["sourceTree"],str(first["runId"]),str(first["runAttempt"]))==(source,tree,str(run),"1"),"native-source-binding")
    need({k:v for k,v in data["collector-status.json"].items() if k!="nativeWrapperExit"}==dict(
         firstErrorCollectorExit=0,independentStillCollectorExit=0,sequenceBindingCollectorExit=0,sequenceComparisonExit=0),"collector-status")
    need(first["nativeWrapperExit"]==scroll["nativeExit"]==data["collector-status.json"]["nativeWrapperExit"],"native-exit-mismatch")
    proof=scroll["sandbox"];e,r=proof["engine"],proof["renderer"]
    need(proof["exactBrowserProcess"] is True and e["uid"]==r["uid"]>0 and r["ns"]>e["ns"] and
         r["seccomp"]==2 and r["filters"]>e["filters"],"native-sandbox-proof")
    need((scroll["scopeCount"],scroll["passedFrames"],scroll["failedFrames"],scroll["usedApproved003"])==(35,141,0,1),"sequence-verdict")
    stills=still["rows"]
    need(len(stills)==len({x["project"] for x in stills})==12 and
         all(x["result"]=="pixels-match-diagnostic" and x["expected"]==x["actual"] for x in stills),"still-verdict")
    pixels={s["scope"]:s for s in scroll["scopeResults"]}
    need(len(pixels)==len(scroll["scopeResults"])==len(bindings["bindings"])==35,"scope-count")
    src=dict(sourceCommit=source,sourceTree=tree,runId=str(run),attempt="1")
    records=[]; changed=0;frames=0
    def blob(path): return git("show",source+":"+path.as_posix())
    for row in bindings["bindings"]:
        p,s,env=row["project"],row["caseId"],row["environmentHash"]
        need(bool(SAFE.fullmatch(p) and SAFE.fullmatch(s) and HEX64.fullmatch(env)) and row["dependencyHash"]==dep,"scope-binding")
        ref=Path("react-app")/row["reference"]
        default=DIR/f"sequence-{s}-{p}-linux.json"
        need(ref in {default,DIR/f"sequence-{s}-env-{env}-{p}-linux.json"},"selected-reference-path")
        raw=blob(ref);legacy=blob(default)
        need(sha(raw)==row["referenceManifestSha256"],"selected-reference-digest")
        binding=json.loads(raw)["binding"]; prior=json.loads(legacy)
        actual={**binding,"dependencyHash":dep,"environmentHash":env}
        need({k for k in binding if binding[k]!=actual[k]}==set(row["differingFields"])
             and sha(canon(actual))==row["actualBindingSha256"] and
             sha(canon(actual["schedule"]))==row["scheduleSha256"],"binding-or-schedule-digest")
        need(set(actual)==set(prior["binding"]) and all(actual[k]==v for k,v in prior["binding"].items() if k not in {"dependencyHash","environmentHash"}),"legacy-binding-drift")
        case=pixels.pop(f"{p}/{s}")
        images=prior["images"]
        need(case["total"]==case["passed"]==len(images)==len(row["frames"]) and not case["failed"],"scope-pixel-evidence")
        dest=DIR/f"sequence-{s}-env-{env}-{p}-linux.json"
        new=[]; changes=[]
        for im, obs in zip(images,row["frames"],strict=True):
            frames+=1
            logical=im["name"]; digest=im["sha256"]
            need(logical==f"sequence-{s}-{obs['label']}.png" and bool(HEX64.fullmatch(obs["actualSha256"])),"frame-identity")
            if (p,s,logical)==(PROJECT,STATE,LOGICAL_003):
                need(digest==LEGACY_003 and obs["actualSha256"]==APPROVED_003,"approved-frame-003-mismatch")
                changes.append(dict(label=obs["label"],priorSha256=digest,approvedSha256=APPROVED_003))
                digest=APPROVED_003;changed+=1
            else:
                physical=DIR/expected_media_frame_name(dest,actual,logical,digest)
                need(sha(blob(physical))==digest,"unchanged-approved-frame-digest")
            new.append({**im,"sha256":digest})
        records.append(dict(kind="unsigned-media-review-record",approvalRequired=True,
             candidateSource=src,project=p,state=s,binding=actual,bindingSha256=sha(canon(actual)),
             images=new,imagesSha256=sha(canon(new)),priorManifestSha256=sha(legacy),changedFrames=changes))
    need(not pixels and frames==141 and changed==1,"complete-media-inventory")
    return dict(kind="unsigned-media-review-bundle",approvalRequired=True,archiveSha256=archive_digest,
         checkedPixelSummarySha256=sha(canon(scroll)),scopeCount=35,frameCount=141,source=src,
         records=sorted(records,key=lambda x:(x["project"],x["state"])))

def previous_main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("archive",type=Path);p.add_argument("sha");p.add_argument("source");p.add_argument("tree")
    p.add_argument("run",type=int);p.add_argument("dependency");p.add_argument("out",type=Path)
    a=p.parse_args()
    data=unpack(a.archive,a.sha)
    body=project(data,a.source,a.tree,a.run,a.dependency,a.sha)
    with a.out.open("xb") as f:f.write(canon(body)+b"\n")
    print("Unsigned evidence only:",body["scopeCount"],"scopes,",body["frameCount"],"frames, 12 stills")


def main():
    from collections import Counter
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("archive",type=Path);p.add_argument("sha");p.add_argument("source");p.add_argument("tree")
    p.add_argument("run",type=int);p.add_argument("dependency");p.add_argument("out",type=Path)
    p.add_argument("alias",type=Path)
    a=p.parse_args()
    REQUIRED.remove('library-still-summary.json')
    REQUIRED.update(('runtime.json','all-media-still-summary.json'))
    data=unpack(a.archive,a.sha)
    s=data['all-media-still-summary.json']; r=data['runtime.json']; b=data['bindings.json']
    need(s['expected']==s['matched']==len(s['rows'])==24 and Counter(x['kind'] for x in s['rows'])=={'library':12,'detail':6,'picker':6},'all-still-count')
    need(len({(x['kind'],x['project']) for x in s['rows']})==24 and all(x['result']=='pixels-match-diagnostic' and x['expected']==x['actual'] for x in s['rows']),'all-still-verdict')
    need(r['runtime']['kernel']=='7.0.0-1018-aws' and r['runtime']['browserVersion']=='159.0.8154.58','aws-worker')
    need(r['setup']=='locked-shared-release-system-dependencies-and-ubuntu-fonts' and r['fontHashes']==['412380f8c3c4e1c6534e03ae8d96752b8cbbae3dc899f8a0c37ab5a093265c44'] and r['verifiedMarkers']==17 and r['environmentHashCount']==8 and len(set(r['environmentHashes']))==r['environmentHashCount'],'runtime-inventory')
    need({x['environmentHash'] for x in b['bindings']}==set(r['environmentHashes']),'runtime-binding')
    adapted={**data,'library-still-summary.json':{'rows':[x for x in s['rows'] if x['kind']=='library']}}
    out=project(adapted,a.source,a.tree,a.run,a.dependency,a.sha)
    row=next(x for x in out['records'] if (x['project'],x['state'])==(PROJECT,STATE))
    env=row['binding']['environmentHash']
    need(sha(a.alias.read_bytes())==APPROVED_003 and env=='0deb25b49b199656e445ff35084bc0cde3020d2367345666d61f4bebf7a16275','approved-alias-identity')
    out.update(stillCount=24,checkedAllStillsSha256=sha(canon(s)),checkedRuntimeSha256=sha(canon(r)),runnerProfile='aws-shared-release-setup')
    with a.out.open("xb") as f:f.write(canon(out)+b"\n")
if __name__=='__main__':main()
