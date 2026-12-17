"""Exact AWS metadata-review route for the current Media source."""
import hashlib,json,re
from verify_azure_batch import owner

SRC="1c7ac0c624a56943db5f27324bc9be5e7e2088ed"
TREE="99fa491ea81e633e170a39934b7981a6e0b74039"
REPO="woodkill00/base2"
BRANCH="base2-media-reference-approval"
APP_PATH=".github/workflows/pr107-aws-shared-metadata-once.yml"
APP_HEAD="3c8f8b418543988d4a68d5a94e8d106fe9d52218"
APP_WORKFLOW=458510609
APP_SHA="f54361e005587f76558ec71580cfb82993fefe20bf0336152f81194ecbbe9828"
BUNDLE_PATH=".github/aws-shared-media-review/unsigned.json"
BUNDLE_SHA="191e8737dc4941a2f8203c64eb3c142c9368662c92b05bd5d818aa532f60f9bc"
CAPTURE_HEAD="a5426375fec60dbd5ee699b22e886fc6240de73c"
CAPTURE_PATH=".github/workflows/pr107-media-dual-shared-proof-once.yml"
CAPTURE_SHA="8d84de1a5324e7ddce7fec1da47b888247f94dc84dfd3ebb96cbf4e2c5ad0393"
CAPTURE=50159251490
CAPTURE_WORKFLOW=458483995
CAPTURE_NAME="Azure approved native Media or independent AWS evidence"
CAPTURE_JOB=154688856998
ARTIFACT_SHA="12add0a459fce24b65451cfe0f5560187c6482462d3d06ee3a173c748119cb1a"
WORKER=dict(architecture="x86_64",image="20261129.29.1",kernel="7.0.0-1018-aws",os="ubuntu",osVersion="24.04")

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
    require(worker==WORKER and registration==expected_registration(registration["approvalRunId"]),"aws-shared-registration")
    run=registration["approvalRunId"]
    require(type(run) is int and run==50164747166,"invalid-approval-run")
    require((workflow["id"],workflow["path"])==(APP_WORKFLOW,APP_PATH),"unexpected-approval-workflow")
    run_identity(review,run,APP_WORKFLOW,APP_HEAD,APP_PATH,"success")
    run_identity(capture,CAPTURE,CAPTURE_WORKFLOW,CAPTURE_HEAD,CAPTURE_PATH,"failure")
    require(reviewjob["id"]==154696840450,"unexpected-review-job-id")
    require((reviewjob["name"],reviewjob["head_sha"],reviewjob["run_id"],reviewjob["run_attempt"],
             reviewjob["status"],reviewjob["conclusion"])==("review",APP_HEAD,run,1,"completed","success")
            and any(s["name"]=="Verify protected approval and exact AWS capture; replay saved metadata"
                    and s["conclusion"]=="success" for s in reviewjob["steps"]),"unexpected-review-job")
    require((capturejob["id"],capturejob["name"],capturejob["head_sha"],capturejob["run_id"],capturejob["run_attempt"],
             capturejob["status"],capturejob["conclusion"])==(CAPTURE_JOB,CAPTURE_NAME,CAPTURE_HEAD,CAPTURE,1,"completed","failure"),
            "unexpected-capture-job")
    owner(reviewers);owner(captureowners)
    require((source["sha"],source["tree"]["sha"])==(SRC,TREE),"unexpected-source")
    for raw,h in ((reviewbytes,APP_SHA),(capturebytes,CAPTURE_SHA),(bundle,BUNDLE_SHA)):
        require(hashlib.sha256(raw).hexdigest()==h,"unexpected-immutable-proof-digest")
    marker=(f"protected-aws-shared-media-metadata-review approved bundle={BUNDLE_SHA} source={SRC} tree={TREE} "
            f"capture={CAPTURE} scopes=35 frames=141 stills=24 run={run}")
    require([s for s in proof_lines(reviewlog) if s.startswith("protected-aws-shared-media-metadata-review ") ]==[marker],"missing-exact-review-marker")
    lines=proof_lines(capturelog)
    for expected in ("runnerImage=20261129.29.1 kernel=7.0.0-1018-aws","Selected evidence lane: fresh_capture",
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
    native=[json.loads(s.partition(" ")[2]) for s in lines if s.startswith("media-first-native-failure ")]
    require(len(native)==1 and (native[0]["browserProject"],native[0]["caseId"],native[0]["cause"],native[0]["nativeExit"])==
            ("chromium-compact","media-detail","runner-reference-mismatch",1),"wrong-native-result")
    scroll=single('{"kind":"media-full-matrix-evidence",')
    require((scroll["scopeCount"],scroll["passedFrames"],scroll["failedFrames"])==(35,141,0),"missing-scroll-proof")
    still=single('{"kind":"media-independent-still-diagnostic",')
    require(len(still["rows"])==len({(x["kind"],x["project"]) for x in still["rows"]})==24 and
            all(x["result"]=="pixels-match-diagnostic" and x["expected"]==x["actual"] for x in still["rows"]),"missing-still-proof")
    require(lines.count("Media runtime validation exit=0")==1,"missing-runtime-verdict")
    row=json.loads(bundle)
    require(row.get("runnerProfile")=="aws-shared-release-setup" and row.get("stillCount")==24,"wrong-aws-bundle-scope")
    require(row["source"]==dict(sourceCommit=SRC,sourceTree=TREE,runId=str(CAPTURE),attempt="1")
            and row["archiveSha256"]==ARTIFACT_SHA and row["approvalRequired"] is True
            and (len(row["records"]),row["scopeCount"],row["frameCount"])==(35,35,141),"bundle-identity-mismatch")
