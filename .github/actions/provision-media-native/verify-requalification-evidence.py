"""Admit one immutable, sandboxed Azure diagnostic as review evidence only."""
import hashlib
import json
import re

REPO = "woodkill00/base2"
RUN = 49944789186
JOB = 153941682772
WORKFLOW_ID = 457276415
WORKFLOW_HEAD = "850c937d92ee46ac45c1d8f0d1a1fd3180e9fc41"
WORKFLOW = ".github/workflows/pr107-media-requalification-once.yml"
WORKFLOW_DIGEST = "cda80f5f7610fbdb9ffa9cc8a2a9807f8dc7a7096c3d58c4652795a0eac07b9f"
SOURCE = "e1bed66d2259bdd50cb4290ed113d51ad1d297fe"
TREE = "531631918af03c0d8304cd74d71ddcba4320f1d5"
IMAGE = "20261129.29.1"
KERNEL = "7.0.0-1020-azure"
ARTIFACT = 17067840597
ARCHIVE = "e204db10dfdcaa3e07ffb69b57472978361611fe226998c3b3b5367496a7efb5"
BUNDLE = "608b8dde1dc933ee1be5d494a09f5c2da4c695b62828112954137dbc57b6ea32"
ENVIRONMENT = 30904031875
OWNER = 43331523
ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
STEP = (
    "Verify exact owner approval and select one bounded runner lane",
    "Check out the exact frozen source for evidence only",
    "Stage exact protected tooling before any candidate program runs",
    "Run the normal Media entry point with one sandboxed worker",
    "Retain safe still and sequence evidence separately",
    "Clean isolated trial tools and private captures",
)


def sha(value):
    return hashlib.sha256(value).hexdigest()


def strict(pairs):
    d = dict(pairs)
    if len(d) != len(pairs):
        raise ValueError("duplicate")
    return d


def prove(*, run, job, logs, repo, evidence_run, evidence_attempt, evidence_head,
          evidence_job, candidate, candidate_tree, image, kernel, bundle, workflow_bytes,
          artifact, approval_decisions):
    try:
        if (repo,evidence_run,evidence_attempt,evidence_head,evidence_job,candidate,
            candidate_tree,image,kernel)!=(REPO,RUN,1,WORKFLOW_HEAD,JOB,SOURCE,TREE,IMAGE,KERNEL):
            return False
        if (run["id"],run["workflow_id"],run["head_sha"],run["run_attempt"],run["path"],
            run["event"],run["status"],run["head_branch"],run["conclusion"])!=(
                RUN,WORKFLOW_ID,WORKFLOW_HEAD,1,WORKFLOW,"push","completed",
                "base2-media-reference-approval","failure"):
            return False
        if any(run[k]["full_name"]!=REPO for k in ("repository","head_repository")):
            return False
        if (job["id"],job["run_id"],job["name"],job["status"],job["conclusion"])!=(JOB,RUN,"media","completed","failure"):
            return False
        steps={x["name"]:x["conclusion"] for x in job["steps"]}
        if len(steps)!=len(job["steps"]) or any(steps.get(x)!="success" for x in STEP):
            return False
        if steps.get("Preserve native status; evidence is not approval")!="failure":
            return False
        if (artifact["id"],artifact["name"],artifact["digest"],artifact["expired"],
            artifact["workflow_run"]["id"])!=(ARTIFACT,"base2-pr107-media-requalification-safe","sha256:"+ARCHIVE,False,RUN):
            return False
        if not (0<len(workflow_bytes)<=65536 and sha(workflow_bytes)==WORKFLOW_DIGEST
                and 0<len(bundle)<=1024*1024 and sha(bundle)==BUNDLE):
            return False
        review=json.loads(bundle,object_pairs_hook=strict)
        if review["archiveSha256"]!=ARCHIVE:
            return False
        decisions=[r for r in approval_decisions if any(e["id"]==ENVIRONMENT and
                   e["name"]=="base2-media-reference-review" for e in r["environments"])]
        if len(decisions)!=1 or decisions[0]["state"]!="approved" or decisions[0]["user"]["id"]!=OWNER or decisions[0]["user"]["type"]!="User":
            return False
        if not 0<len(logs)<=1024*1024:
            return False
        lines=[ANSI.sub("",raw).partition(" ")[2].strip() for raw in logs.decode("utf-8","replace").splitlines()]
        workers=[m.groups() for line in lines if (m:=re.fullmatch(r"runnerImage=([A-Za-z0-9._+-]+) kernel=([A-Za-z0-9._+-]+)",line))]
        if workers!=[(IMAGE,KERNEL)]:
            return False
        markers={}
        for line in lines:
            if line.startswith('{"key":'):
                obj=json.loads(line,object_pairs_hook=strict)
                key=obj.get("key")
                if key in {"guarded-run-blocked","native-forced-stop"}:
                    return False
                if key in {"native-result","actual-test-renderer-proof","isolated-browser-preflight"}:
                    if key in markers:
                        return False
                    markers[key]=obj["value"]
        first=[json.loads(x.split(" ",1)[1],object_pairs_hook=strict) for x in lines if x.startswith("media-first-native-failure {")]
        if len(first)!=1 or tuple(first[0].get(k) for k in
             ("sourceCommit","sourceTree","runId","runAttempt","cause","nativeExit","nativeSignal","nativeWrapperExit"))!=(
                 SOURCE,TREE,str(RUN),"1","runner-reference-mismatch",1,None,1):
            return False
        if markers.get("native-result")!={"exit":1,"signal":None} or markers.get("isolated-browser-preflight")!={
            "result":"passed","chrome":"159.0.8154.58","image":IMAGE,"kernel":KERNEL}:
            return False
        p=markers["actual-test-renderer-proof"]
        engine,renderer=p["engine"],p["renderer"]
        if not (p["exactBrowserProcess"] is True and type(renderer["uid"]) is int and renderer["uid"]>0
                and engine["uid"]==renderer["uid"] and renderer["seccomp"]==2
                and renderer["filters"]>engine["filters"] and renderer["ns"]>engine["ns"]):
            return False
        return (lines.count("media-reference-count 35 unavailable 0 truncated False")==1 and
                lines.count("Private trial cleanup verified.")==1 and
                lines.count('{"nativeWrapperExit":1,"firstErrorCollectorExit":0,"independentStillCollectorExit":0,"sequenceBindingCollectorExit":0,"sequenceComparisonExit":0}')==1)
    except (KeyError,TypeError,ValueError,AttributeError,RecursionError):
        return False
