"""Check exact, owner-reviewed Media evidence for either qualified runner."""
import hashlib
import json
from pathlib import Path

from verify_aws_shared import proof_lines, require, run_identity
from verify_azure_batch import owner

SRC = "43ec87c543b741ce3e47207d10df2ceb08b799d9"
TREE = "f81eece7d58ef73ceed1887fb92e3e6ac156c276"
STEP = "Validate exact owner decision and signed-off evidence inventory"
PROFILES = {
    50267797608: dict(
        provider="aws", kernel="7.0.0-1018-aws", review_job=155042144571,
        review_workflow=459045160, review_head="fecbfc5c43d4f0c51b0de6773f5124b83a2f88c4",
        review_sha="99a7731be85c823eedd7d8d33510a0f13095e5040f08a9cf67f79a74823f1391",
        proposal=".github/adjacent-review/pr107-current-aws-media-unsigned.json",
        proposal_sha="b4fa1558a858206893c39b0f6c613665c535445011500d066cbe9290e6f6b626",
        projection_sha="0c5c0a0a3a9df1ccb4e8e3d36607a894c04b19755ca2c6806ac24cee4cf6de44",
        capture=50262485513, capture_workflow=456015954, capture_job=155034357824,
        capture_name="Compare all 24 Media stills plus scroll evidence",
        capture_head="f74a0ceda7c581fce0c343ed670f354f4045e989",
        capture_path=".github/workflows/pr107-native-candidate-capture-once.yml",
        capture_sha="964b16695708aa6ec5b009b40a72dd01dd88bcdcffdd69b136d05170a63dafee",
        archive_sha="d06d614aaff72b968da4cda3ccf11ca139a469436017c8e2b579051fcd89c537",
        summary="matched-stills=24 matched-scroll-frames=141 image-changes=0",
    ),
    50270877964: dict(
        provider="azure", kernel="7.0.0-1020-azure", review_job=155052635419,
        review_workflow=459064688, review_head="b958dc0bd99a1defa6740334cdb68f12dc54dd3b",
        review_sha="31e770c58a4dbb05b07d7f7eacf03c04cd3dd69ca1db95e5ab92b7217e78fb7c",
        proposal=".github/adjacent-review/pr107-current-azure-media-projection.json",
        proposal_sha="27ca00e8ffb20a9462e311bf870e5680f3a319e1886ac88aca1c95fbf076fa40",
        projection_sha="27ca00e8ffb20a9462e311bf870e5680f3a319e1886ac88aca1c95fbf076fa40",
        capture=50237081874, capture_workflow=457528406, capture_job=154941814107,
        capture_name="media", capture_head="75062df1b4f9b8ad07c6887e93dcc2b247818792",
        capture_path=".github/workflows/pr107-batched-visual-qualification-once.yml",
        capture_sha="000943312ab7d553f42f38fb1f73a3f2bab4f10d8b5441a0fb467e8874cbacff",
        archive_sha="8a1e6609bf459e284817d7982727697e904191ac984de8c6b79c1c6625761d01",
        summary="library-stills=12 matched-scroll-frames=141 prior-approved-scoped-copy=1",
    ),
}


def expected(run):
    p = PROFILES[run]
    worker = dict(architecture="x86_64", image="20261129.29.1", kernel=p["kernel"],
                  os="ubuntu", osVersion="24.04")
    registration = dict(approvalRunId=run, approvalHeadSha=p["review_head"],
        approvalWorkflowId=p["review_workflow"], bundleSha256=p["projection_sha"],
        candidateCommit=SRC, candidateTree=TREE, evidenceAttempt=1,
        evidenceHeadSha=p["capture_head"], evidenceJobId=p["capture_job"],
        evidenceRunId=p["capture"])
    return worker, registration


def verify(worker, registration, *, api, immutable, log):
    run = registration["approvalRunId"]
    p = PROFILES[run]
    require((worker, registration) == expected(run), "candidate-worker-registration-mismatch")
    provider = p["provider"]
    path = f".github/workflows/pr107-current-{provider}-media-metadata-review-once.yml"
    workflow = api("candidate-review-workflow", f"actions/workflows/{p['review_workflow']}")
    require((workflow["id"], workflow["path"]) == (p["review_workflow"], path), "candidate-review-workflow-mismatch")
    review = api("candidate-review-run", f"actions/runs/{run}")
    require(review["status"] != "waiting", f"{provider}-candidate-review-awaiting-owner-approval")
    run_identity(review, run, p["review_workflow"], p["review_head"], path, "success")
    job = api("candidate-review-job", f"actions/jobs/{p['review_job']}")
    require((job["id"], job["name"], job["head_sha"], job["run_id"], job["run_attempt"],
             job["status"], job["conclusion"]) ==
            (p["review_job"], "review", p["review_head"], run, 1, "completed", "success"),
            "candidate-review-job-mismatch")
    require(sum(s["name"] == STEP and s["conclusion"] == "success" for s in job["steps"]) == 1,
            "candidate-review-verification-step-missing")
    owner(api("candidate-review-owner", f"actions/runs/{run}/approvals"))
    immutable(path, p["review_head"], p["review_sha"])
    proposal, blob = immutable(p["proposal"], p["review_head"], p["proposal_sha"])
    marker = (f"protected-metadata-review approved bundle={p['proposal_sha']} "
              f"profile={provider}-current-media scopes=35 {p['summary']} source={SRC} run={run}")
    lines = proof_lines(log("candidate-review-log", p["review_job"], "review"))
    require([line for line in lines if line.startswith("protected-metadata-review ")] == [marker],
            "candidate-review-marker-mismatch")

    source = api("candidate-reviewed-source", f"git/commits/{SRC}")
    require((source["sha"], source["tree"]["sha"]) == (SRC, TREE), "candidate-source-tree-mismatch")
    capture = p["capture"]
    cap = api("candidate-capture-run", f"actions/runs/{capture}")
    run_identity(cap, capture, p["capture_workflow"], p["capture_head"], p["capture_path"], "failure")
    job = api("candidate-capture-job", f"actions/jobs/{p['capture_job']}")
    require((job["id"], job["name"], job["head_sha"], job["run_id"], job["run_attempt"],
             job["status"], job["conclusion"]) ==
            (p["capture_job"], p["capture_name"], p["capture_head"], capture, 1, "completed", "failure"),
            "candidate-capture-job-mismatch")
    owner(api("candidate-capture-owner", f"actions/runs/{capture}/approvals"))
    immutable(p["capture_path"], p["capture_head"], p["capture_sha"])
    evidence = proof_lines(log("candidate-capture-log", p["capture_job"], p["capture_name"]))
    for value in (f"runnerImage={worker['image']} kernel={worker['kernel']}", "Private trial cleanup verified."):
        require(evidence.count(value) == 1, "candidate-worker-or-cleanup-evidence-missing")
    renderer = [json.loads(line)["value"] for line in evidence
                if line.startswith('{"key":"actual-test-renderer-proof",')]
    require(len(renderer) == 1, "candidate-renderer-evidence-count")
    s = renderer[0]
    e, r = s["engine"], s["renderer"]
    require(s["exactBrowserProcess"] is True and e["uid"] == r["uid"] > 0 and r["ns"] > e["ns"]
            and r["seccomp"] == 2 and r["filters"] > e["filters"], "candidate-renderer-sandbox-unverified")

    # AWS was reviewed as a metadata patch; the protected consumer needs its
    # deterministic canonical projection. Azure was reviewed in native format.
    bundle = (Path(__file__).with_name("pr107-current-aws-media-projection.json").read_bytes()
              if provider == "aws" else proposal)
    require(hashlib.sha256(bundle).hexdigest() == p["projection_sha"], "candidate-projection-digest-mismatch")
    b = json.loads(bundle)
    require(b["kind"] == "unsigned-media-review-bundle" and b["approvalRequired"] is True
            and b["source"] == dict(sourceCommit=SRC, sourceTree=TREE, runId=str(capture), attempt="1")
            and b["archiveSha256"] == p["archive_sha"]
            and (len(b["records"]), b["scopeCount"], b["frameCount"]) == (35, 35, 141),
            "candidate-projection-inventory-mismatch")
    return dict(authorization=dict(registration, purpose="media-reference-metadata-only", approvalAttempt=1,
                approvalEnvironmentId=30904031875, reviewerId=43331523,
                sourceBatchBundleSha256=p["proposal_sha"], sourceBatchBlob=blob),
                bundleText=bundle.decode("utf-8"))
