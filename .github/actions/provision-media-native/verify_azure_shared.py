"""Exact AWS metadata-review route for the current Media source."""
import hashlib,json,re
from verify_azure_batch import owner

SRC="1c7ac0c624a56943db5f27324bc9be5e7e2088ed"
TREE="99fa491ea81e633e170a39934b7981a6e0b74039"
REPO="woodkill00/base2"
BRANCH="base2-media-reference-approval"
APP_PATH=".github/workflows/pr107-azure-shared-metadata-once.yml"
APP_HEAD="bdae742bfb9f3c370ade0a3e3affff78c300fab6"
APP_WORKFLOW=458465621
APP_SHA="045282a3e289939f68e1d19aa12a9c21591cd8f82f8134272041d948286e5bff"
BUNDLE_PATH=".github/azure-shared-media-review/unsigned.json"
BUNDLE_SHA="7283accc6042f3f27596bf178328d0fdeead5b4494e428eea41f1a7b32985ab3"
CAPTURE_HEAD="e40947692007acdbad0b967ee96444104162f38d"
CAPTURE_PATH=".github/workflows/pr107-media-all-stills-once.yml"
CAPTURE_SHA="a4dca4bb2a09678a96a8d8f1844f06ab26a5383c02f14a66f735f8835db47b5c"
CAPTURE=50152215162
CAPTURE_WORKFLOW=458448054
CAPTURE_NAME="Compare all 24 Media stills plus scroll evidence"
CAPTURE_JOB=154653303350
ARTIFACT_SHA="10edec9ea2d7152dcfff53dfbac8fb0bc819de0ebf388c8b1427ab54bb522f36"
WORKER=dict(architecture="x86_64",image="20261129.29.1",kernel="7.0.0-1020-azure",os="ubuntu",osVersion="24.04")

def require(value, reason):
    if not value: raise ValueError(reason)

def expected_registration(run):
    return dict(approvalRunId=run,approvalHeadSha=APP_HEAD,approvalWorkflowId=APP_WORKFLOW,
       bundleSha256=BUNDLE_SHA,candidateCommit=SRC,candidateTree=TREE,evidenceAttempt=1,
       evidenceHeadSha=CAPTURE_HEAD,evidenceJobId=CAPTURE_JOB,evidenceRunId=CAPTURE)

def proof_lines(raw):
    require(0<len(raw)<=2*1024*1024,"job-log-size-unverified")
    stamp=re.compile(r"^20\d\d-\d\d-\d\dT[0-9:.]+Z ")
    return [l[stamp.match(l).end():] for l in raw.decode("utf8").splitlines()
            if stamp.match(l) and chr(27) not in l]

def run_identity(data, ident, workflow, head, path, result):
    require((data["id"],data["workflow_id"],data["head_sha"],data["path"],data["event"],
       data["head_branch"],data["run_attempt"],data["status"],data["conclusion"],data["repository"]["full_name"])
       ==(ident,workflow,head,path,"push",BRANCH,1,"completed",result,REPO),"unexpected-run-identity")

def verify(*,worker,registration,review,reviewjob,workflow,reviewers,reviewlog,source,capture,capturejob,
           captureowners,capturelog,reviewbytes,capturebytes,bundle):
    require(worker==WORKER and registration==expected_registration(registration["approvalRunId"]),"azure-shared-registration")
    run=registration["approvalRunId"]
    require(type(run) is int and run==50155598422,"invalid-approval-run")
    require((workflow["id"],workflow["path"])==(APP_WORKFLOW,APP_PATH),"unexpected-approval-workflow")
    run_identity(review,run,APP_WORKFLOW,APP_HEAD,APP_PATH,"success")
    run_identity(capture,CAPTURE,CAPTURE_WORKFLOW,CAPTURE_HEAD,CAPTURE_PATH,"failure")
    require((reviewjob["name"],reviewjob["head_sha"],reviewjob["run_id"],reviewjob["run_attempt"],
             reviewjob["status"],reviewjob["conclusion"])==("review",APP_HEAD,run,1,"completed","success")
            and any(s["name"]=="Verify protected approval and exact Azure capture; replay saved metadata"
                    and s["conclusion"]=="success" for s in reviewjob["steps"]),"unexpected-review-job")
    require((capturejob["id"],capturejob["name"],capturejob["head_sha"],capturejob["run_id"],capturejob["run_attempt"],
             capturejob["status"],capturejob["conclusion"])==(CAPTURE_JOB,CAPTURE_NAME,CAPTURE_HEAD,CAPTURE,1,"completed","failure"),
            "unexpected-capture-job")
    owner(reviewers);owner(captureowners)
    require((source["sha"],source["tree"]["sha"])==(SRC,TREE),"unexpected-source")
    for raw,h in ((reviewbytes,APP_SHA),(capturebytes,CAPTURE_SHA),(bundle,BUNDLE_SHA)):
        require(hashlib.sha256(raw).hexdigest()==h,"unexpected-immutable-proof-digest")
    marker=(f"protected-azure-shared-media-metadata-review approved bundle={BUNDLE_SHA} source={SRC} tree={TREE} "
            f"capture={CAPTURE} scopes=35 frames=141 stills=24 run={run}")
    require([s for s in proof_lines(reviewlog) if s.startswith("protected-azure-shared-media-metadata-review ") ]==[marker],"missing-exact-review-marker")
    lines=proof_lines(capturelog)
    for expected in ("runnerImage=20261129.29.1 kernel=7.0.0-1020-azure","Selected evidence lane: fresh_capture",
                     "Native Media launcher exit=1","Private trial cleanup verified."):
        require(lines.count(expected)==1,"missing-exact-capture-markers")
    def single(prefix):
        rows=[json.loads(s) for s in lines if s.startswith(prefix)]
        require(len(rows)==1,"ambiguous-native-proof")
        return rows[0]
    browser=single('{"key":"isolated-browser-preflight",')["value"]
    require(browser==dict(result="passed",chrome="159.0.8154.58",image=WORKER["image"],kernel=WORKER["kernel"]),"wrong-browser-proof")
    sandbox=single('{"key":"actual-test-renderer-proof",')["value"]
    e,r=sandbox["engine"],sandbox["renderer"]
    require(sandbox["exactBrowserProcess"] is True and e["uid"]==r["uid"]>0 and r["ns"]>e["ns"] and r["seccomp"]==2
            and r["filters"]>e["filters"],"missing-renderer-proof")
    scroll=single('{"kind":"media-full-matrix-evidence",')
    require((scroll["scopeCount"],scroll["passedFrames"],scroll["failedFrames"])==(35,141,0),"missing-scroll-proof")
    still=single('{"kind":"media-independent-still-diagnostic",')
    require(len(still["rows"])==len({(x["kind"],x["project"]) for x in still["rows"]})==24 and
            all(x["result"]=="pixels-match-diagnostic" and x["expected"]==x["actual"] for x in still["rows"]),"missing-still-proof")
    require(lines.count("Media runtime validation exit=0")==1,"missing-runtime-verdict")
    row=json.loads(bundle)
    require(row.get("runnerProfile")=="azure-shared-release-setup" and row.get("stillCount")==24,"wrong-azure-bundle-scope")
    require(row["source"]==dict(sourceCommit=SRC,sourceTree=TREE,runId=str(CAPTURE),attempt="1")
            and row["archiveSha256"]==ARTIFACT_SHA and row["approvalRequired"] is True
            and (len(row["records"]),row["scopeCount"],row["frameCount"])==(35,35,141),"bundle-identity-mismatch")
