"""Pinned exact-source Media verifier extension; no catalog-controlled trust path.

Wire in seal-review.py only for run IDs in a frozen, independently reviewed
trusted registry. Unknown run IDs remain on the existing verifier unchanged.
Do not register AWS until new owner-gated exact replay is completed and pinned.
"""
import hashlib,json,re
SRC="7029f5b8ea823f53f56b48bdc2985401a4ea6f54"
TREE="7e722d12e51be117bae501cdfce420f2b3b82945"
DEP="e14ec23a59d7dda04d0f30555e8a7d2789ac98ac97dd82c04e4aa437424d02b2"
REPO=1101624274
BRANCH="base2-media-reference-approval"
DIGESTS={
    "aws":"71ece23e41b12db854b3009b7ce0d22d5204fca0267ab6905548fdace1e63cf2",
    "azure":"ede8ea5f396897599d6965ec4c93eea6deab8c50e1172bdf92c2ee88314219c9",
}
CAPTURE={
 "aws": dict(run=50406833868, workflow=459840438, head="630124d328845ff0a75eaec163343692920e8a3a",
    path=".github/workflows/pr107-patched-dependencies-visual-proof-once.yml",job=155530431861,job_name="media",
    cleanup="Clean isolated trial tools and private captures",retention="Retain safe still and sequence evidence separately",
    native="Preserve native status; evidence is not approval",zip="577c216d8ef8b2b70da35fc7a907de43e886518a363e4c7b7548eeb8122c04ef"),
 "azure": dict(run=50413293753,workflow=459875060,head="7377c6ee2557662ea72ace4cb7b8f54dab5f65ca",
    path=".github/workflows/pr107-patched-adjacent-azure-media-once.yml",job=155568100053,job_name="media",
    cleanup="Clean isolated trial tools and private captures",retention="Retain safe still and sequence evidence separately",
    native="Preserve native status; evidence is not approval",zip="a1d28293463b8c0a6289083aa664fde97ced5e545eca27e266796fe3ded60ea3"),
}
AZURE_BASE=dict(run=50442854182,workflow=460027730,head="26f5abc81cf2f7308b58cd55838a8ff65abfaebc",
    path=".github/workflows/pr107-dec19-azure-metadata-review-once.yml",job=155643004291,job_name="review",
    proof_step="Validate exact owner decision and signed-off evidence inventory",
    workflow_sha="71560baa274c278f8bfe296b8c35eb2ec334d7d21ec4f2c0655e3290b6537e0a",
    capture_workflow_sha="f3356193fbba5b443dce7ea5769977a41bf299c7b50c34eb3d0ab7725c58c958",
    group_path=".github/adjacent-review/pr107-dec19-azure-metadata/media-group.json",
    group_sha="e75a102a2bcccc8e45491fdb2108c9fbe8eb691b63e67065555f11b1a23b1642",
    marker="Protected Azure review: 35 Media scopes within existing tolerance, 141 frames and 12 stills; 1 Firefox scope and 4 identical frames. No approved images changed; no references applied; no browser or full gate ran.")
def need(value,code):
    if not value:raise ValueError(code)
def sha(raw):return hashlib.sha256(raw).hexdigest()
def owner(rows):
    match=[r for r in rows if any((e.get("id"),e.get("name"))==(30904031875,"base2-media-reference-review") for e in r["environments"])]
    need(len(match)==1 and match[0]["state"]=="approved" and
         (match[0]["user"]["id"],match[0]["user"]["type"])==(43331523,"User"),"media-catalog-owner")
def run_and_job(api,p,result):
    r=api("media-catalog-run",f"actions/runs/{p['run']}")
    need((r["id"],r["workflow_id"],r["run_attempt"],r["path"].split("@")[0],r["head_sha"],
          r["repository"]["id"],r["head_repository"]["id"],r["head_branch"],r["event"],r["status"],r["conclusion"])==
         (p["run"],p["workflow"],1,p["path"],p["head"],REPO,REPO,BRANCH,"push","completed",result),"media-catalog-run-identity")
    j=api("media-catalog-job",f"actions/jobs/{p['job']}")
    need((j["id"],j["run_id"],j["run_attempt"],j["head_sha"],j["name"],j["status"],j["conclusion"])==
         (p["job"],p["run"],1,p["head"],p["job_name"],"completed",result),"media-catalog-job-identity")
    owner(api("media-catalog-owner",f"actions/runs/{p['run']}/approvals"))
    return j
def job_step(j,name,status):
    need([s["conclusion"] for s in j["steps"] if s["name"]==name]==[status],"media-catalog-job-step")
def expected(profile,p):
    cap=CAPTURE[profile]
    worker=dict(os="ubuntu",osVersion="24.04",image="20261129.29.1",architecture="x86_64",
                kernel="7.0.0-1018-aws" if profile=="aws" else "7.0.0-1020-azure")
    auth=dict(approvalRunId=p["run"],approvalHeadSha=p["head"],approvalWorkflowId=p["workflow"],
              candidateCommit=SRC,candidateTree=TREE,evidenceRunId=cap["run"],evidenceAttempt=1,
              evidenceJobId=cap["job"],evidenceHeadSha=cap["head"],bundleSha256=DIGESTS[profile])
    return worker,auth
def verify(profile,p,worker,registration,*,api,immutable,proof_lines,logs,bundle):
    # p comes only from immutable protected-action code; do not derive it from candidate.
    need(profile in CAPTURE and worker==expected(profile,p)[0] and registration==expected(profile,p)[1],
         "media-catalog-worker-registration")
    if profile=="azure":
        need(all(p.get(k)==v for k,v in AZURE_BASE.items()),"media-catalog-azure-pin")
    else:
        need(p["run"] not in {50446644251,50442854182} and
             p["path"]==".github/workflows/pr107-aws-complete-media-catalog-once.yml" and
             p["job_name"]=="aws-complete-media-catalog","media-catalog-complete-aws-hosted-pin")
    cap=CAPTURE[profile]
    session=run_and_job(api,p,"success")
    job_step(session,p["proof_step"],"success")
    if profile=="aws":
        job_step(session,"Retain AWS-only exact Media catalog replay records","success")
        job_step(session,"Remove exact AWS catalog replay scratch","success")
    immutable(p["path"],p["head"],p["workflow_sha"])
    if profile=="azure": immutable(p["group_path"],p["head"],p["group_sha"])
    cap_job=run_and_job(api,cap,"failure")
    for k,conclusion in (("cleanup","success"),("retention","success"),("native","failure")):
        job_step(cap_job,cap[k],conclusion)
    immutable(cap["path"],cap["head"],p["capture_workflow_sha"])
    exact=api("media-catalog-source-tree",f"git/commits/{SRC}")
    need((exact["sha"],exact["tree"]["sha"])==(SRC,TREE),"media-catalog-source-tree")
    lines=proof_lines(logs("media-catalog-hosted-approval",p["job"],p["job_name"]))
    if profile=="azure":
        need([l for l in lines if l.startswith("Protected Azure review:")]==[p["marker"]],"media-catalog-azure-marker")
    else:
        cleanup='{"stage":"aws-catalog-replay-cleanup","status":"passed"}'
        need(lines.count(cleanup)==1,"media-catalog-aws-cleanup-marker")
        accepted=[json.loads(l) for l in lines if l.startswith('{"approvalAttempt":') and
                  '"stage":"protected-media-catalog-replay"' in l]
        need(accepted==[dict(stage="protected-media-catalog-replay",provider="aws",scopeCount=35,frameCount=141,
            priorScopes=34,awsLandscapeFrames=17,ownerApprovedRun=p["run"],approvalAttempt=1,
            evidenceRunId=cap["run"],evidenceJobId=cap["job"],evidenceAttempt=1,priorMetadataReview=50446644251,
            sourceCommit=SRC,sourceTree=TREE,dependencyHash=DEP,bundleSha256=DIGESTS["aws"],
            evidenceZipSha256=cap["zip"],nativeGatePassed=False,productionPromotion=False)],"media-catalog-aws-marker")
    need(0<len(bundle)<=128_000 and sha(bundle)==DIGESTS[profile],"media-catalog-bundle-byte-digest")
    b=json.loads(bundle)
    need(b["kind"]=="unsigned-media-review-bundle" and b["approvalRequired"] is True and
         b["source"]==dict(sourceCommit=SRC,sourceTree=TREE,runId=str(cap["run"]),attempt="1") and
         b["archiveSha256"]==cap["zip"] and b["scopeCount"]==len(b["records"])==35 and b["frameCount"]==141,
         "media-catalog-bundle-identity")
    return dict(authorization=dict(registration,purpose="media-reference-metadata-only",approvalAttempt=1,
                                   approvalEnvironmentId=30904031875,reviewerId=43331523),
                bundleText=bundle.decode("utf-8"))

# Only hard-coded owned registrations in this immutable action are eligible.
# AWS row and asset are anchored to the separately successful hosted replay.
AWS_EXACT_APPROVED = {'capture_workflow_sha': 'b788c4fd442b9498aaf3eb1215b02862b09ac9cd91f71682d0a698f766b874a5', 'head': '0434c8a5f0b65104b49351b757db888f96c30f98', 'job': 155680155124, 'job_name': 'aws-complete-media-catalog', 'path': '.github/workflows/pr107-aws-complete-media-catalog-once.yml', 'proof_step': 'Verify owner identity and replay 34 existing plus 17 scoped AWS landscape frames', 'run': 50454570815, 'workflow': 460108122, 'workflow_sha': '5cf2d714a6c007ae50a088c1afee39e9aaa269456a85bedfcfbead4d9a08f316'}
OWNED_REGISTRY = {AZURE_BASE["run"]: ("azure", AZURE_BASE), AWS_EXACT_APPROVED["run"]: ("aws", AWS_EXACT_APPROVED)}
PENDING_AWS = (SRC,TREE,CAPTURE["aws"]["run"],CAPTURE["aws"]["job"])
def dispatch(worker,registration,*,api,immutable,proof_lines,logs,assets):
    row=OWNED_REGISTRY.get(registration.get("approvalRunId"))
    if row is not None:
        profile,pin=row
        bundle=(assets/f"pr107-7029-{profile}-media-projection.json").read_bytes()
        return verify(profile,pin,worker,registration,api=api,immutable=immutable,proof_lines=proof_lines,
                      logs=logs,bundle=bundle)
    claim=tuple(registration.get(k) for k in (
        "candidateCommit","candidateTree","evidenceRunId","evidenceJobId"))
    if claim==PENDING_AWS or registration.get("approvalRunId")==50454570815:
        raise ValueError("media-catalog-complete-aws-hosted-proof-not-registered")
    return None
