"""Exact AWS metadata-review route for the current Media source."""
import hashlib,json,re
from verify_azure_batch import owner

SRC="1c7ac0c624a56943db5f27324bc9be5e7e2088ed"
TREE="99fa491ea81e633e170a39934b7981a6e0b74039"
REPO="woodkill00/base2"
BRANCH="base2-media-reference-approval"
APP_PATH=".github/workflows/pr107-aws-media-metadata-once.yml"
APP_HEAD="f3fc4046946a61bbca57b5b3f8dc029a0e206273"
APP_WORKFLOW=457625860
APP_SHA="ef858516f7cc12d30c32d22bdb8e68e7c191ca8a98aa1e622f5f01dbab4f4de6"
BUNDLE_PATH=".github/aws-media-review/unsigned.json"
BUNDLE_SHA="93fa1885b49e1a65f260858ed51bdf17c0270d509e858aa6b2413c5c74dee076"
CAPTURE_HEAD="48642491a3282b69841e98d8d190ba0c443af602"
CAPTURE_PATH=".github/workflows/pr107-missing-visual-evidence-once.yml"
CAPTURE_SHA="e84d3802cee1e6fa4228da7ca4317d511cd509335e6c58bdbdc166cecc5f1d40"
CAPTURE=50005191532
CAPTURE_WORKFLOW=457613966
CAPTURE_NAME="Missing evidence (AWS Media or Azure Workspace)"
CAPTURE_JOB=154141345526
ARTIFACT_SHA="c117a5972dd1c98d3529a560d2c72beee48bebdd5fba9217450a619bdb54f644"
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
    require(worker==WORKER and registration==expected_registration(registration["approvalRunId"]),"aws-registration")
    run=registration["approvalRunId"]
    require(type(run) is int and run>0,"invalid-approval-run")
    require((workflow["id"],workflow["path"])==(APP_WORKFLOW,APP_PATH),"unexpected-approval-workflow")
    run_identity(review,run,APP_WORKFLOW,APP_HEAD,APP_PATH,"success")
    run_identity(capture,CAPTURE,CAPTURE_WORKFLOW,CAPTURE_HEAD,CAPTURE_PATH,"failure")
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
    marker=(f"protected-aws-media-metadata-review approved bundle={BUNDLE_SHA} source={SRC} tree={TREE} "
            f"capture={CAPTURE} scopes=35 frames=141 stills=12 run={run}")
    require([s for s in proof_lines(reviewlog) if s.startswith("protected-aws-media-metadata-review ") ]==[marker],"missing-exact-review-marker")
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
    scroll=single('{"kind":"media-full-matrix-evidence",')
    require((scroll["scopeCount"],scroll["passedFrames"],scroll["failedFrames"])==(35,141,0),"missing-scroll-proof")
    still=single('{"kind":"media-library-independent-still-diagnostic",')
    require(len(still["rows"])==len({x["project"] for x in still["rows"]})==12 and
            all(x["result"]=="pixels-match-diagnostic" and x["expected"]==x["actual"] for x in still["rows"]),"missing-still-proof")
    row=json.loads(bundle)
    require(row["source"]==dict(sourceCommit=SRC,sourceTree=TREE,runId=str(CAPTURE),attempt="1")
            and row["archiveSha256"]==ARTIFACT_SHA and row["approvalRequired"] is True
            and (len(row["records"]),row["scopeCount"],row["frameCount"])==(35,35,141),"bundle-identity-mismatch")
