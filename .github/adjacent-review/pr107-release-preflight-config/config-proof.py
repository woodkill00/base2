"""Read-only release configuration proof; never invokes installer or gate."""
import hashlib,json,os,pathlib,re,runpy,subprocess,sys,time
SOURCE="7029f5b8ea823f53f56b48bdc2985401a4ea6f54"
TREE="7e722d12e51be117bae501cdfce420f2b3b82945"
MAIN="2f5b2264712157728b94b77cedf2329296f7c18d"
CANDIDATE="0b723ab546cc95a7ef98a0de92c99bc557a86948"
CANDIDATE_TREE="109dd2522b4736c275cd30dc17e78b3a02f370ad"
ACTION="4bbb502a0d0cfba2dfd9b7543fe66af623610b9d"
DEP="e14ec23a59d7dda04d0f30555e8a7d2789ac98ac97dd82c04e4aa437424d02b2"
MANIFEST="scripts/config/complete-gate-v1.json"
CATALOG=".github/media-reference-release/authorization.json"
WORKFLOW=".github/workflows/release-process-contract.yml"
REGRESSION=".github/tools/test_required_gate_stage_summary.py"
OLD={CATALOG:"7c74a5b23ee626c4465187b23fc21ab207532c3ced5a49b25ebedeedb91eb5c2",
     WORKFLOW:"d2f70ba89586567bead33390801962b2a210ba6216581685402fe48305518ee9"}
INPUTS={CATALOG:("candidate-catalog.json","dfa102ee7e03cc526ceb95ed756708fdb849421d1b27187538cd7840e2c9f102"),
        WORKFLOW:("candidate-workflow.yml","0e706d92d2901e61922321e6eaa7faec50739304569141b36c4ca8aa8cfeb248"),
        REGRESSION:("candidate-regression.py","a9b9c4b9e8725d4db3d6d7f067fa56258e1cc8b7432ec5fd8f3cd4be5cce2328")}
SCRIPT_BLOBS={
 ".github/tools/visual_runner_route.py":"ecf21ddc8f5b546ba1b0c9a07f9935d6a8cd0a68",
 ".github/tools/visual_runner_readiness.py":"8620aa15396e7a411f2eb4f175de46f3c8e4dade",
 ".github/tools/visual_runner_coverage.py":"aef953101ef3022a0bfe5efc0849502762e4bfe6",
 ".github/tools/visual_fix_preflight.py":"8cbc0ab93dd3c1cd654be149e2eaba0fd7c77431",
 ".github/tools/visual_workflow_contract.py":"88a63e3770610e35fb2fcec645175df4242ab4a9",
}
class Blocked(ValueError): pass
def need(x,msg):
    if not x:raise Blocked(msg)
def sha(b):return hashlib.sha256(b).hexdigest()
def git(root,*args):
    return subprocess.check_output(["git","-C",str(root),*args],timeout=15,stderr=subprocess.DEVNULL).decode().strip()
def bounded(path,limit=128000):
    need(path.resolve()==path and path.is_file(),"unsafe-proof-path")
    with path.open("rb") as f: b=f.read(limit+1)
    need(0<len(b)<=limit,"proof-input-bounds")
    return b
def sub(root,args,code=0):
    env={k:v for k,v in os.environ.items() if k not in {"GH_TOKEN","GITHUB_TOKEN","PYTHONPATH","NODE_OPTIONS"}}
    q=subprocess.run(args,cwd=root,env=env,text=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=45)
    need(q.returncode==code,"unexpected-entrypoint-exit")
    need(len(q.stdout)+len(q.stderr)<128000,"proof-output-bounds")
    return q
def no_browser_report():
    return dict(schemaVersion=1,kind="release-config-proof",overlaySource=SOURCE,sourceTree=TREE,
        candidateConfigurationCommit=CANDIDATE,candidateConfigurationTree=CANDIDATE_TREE,
        exactFullCandidateCheckout=False,packageInstallRan=False,protectedProvisionRan=False,
        nativeGateRan=False,browserRan=False,productionPromotion=False,status="blocked",stages=[])
def run(source,inputs,action,out,*,static_test=False):
    # static_test exists only for local fixtures; hosted entry point never sets it.
    report=no_browser_report()
    start=time.monotonic()
    stage="exact-inputs"
    def done(**fields):
        report["stages"].append(dict(stage=stage,status="pass",**fields))
        print(json.dumps(report["stages"][-1],sort_keys=True),flush=True)
    try:
        need((git(source,"rev-parse","HEAD"),git(source,"rev-parse","HEAD^{tree}"))==(SOURCE,TREE),"source-identity")
        need(git(source,"status","--porcelain","--untracked-files=all")=="","source-not-clean")
        git(source,"merge-base","--is-ancestor",MAIN,SOURCE)
        for path,blob in SCRIPT_BLOBS.items():need(git(source,"rev-parse",f"{SOURCE}:{path}")==blob,"script-blob-mismatch")
        for path,digest in OLD.items():need(sha(bounded(source/path))==digest,"legacy-input-digest")
        payload={path:bounded(inputs/n) for path,(n,_) in INPUTS.items()}
        need(all(sha(payload[path])==digest for path,(_,digest) in INPUTS.items()),"candidate-input-digest")
        b=bounded(source/MANIFEST)
        need(sha(b)=="6f9cd49632e1143d0de019a7b585c7555f26d954d2d61bc2a0a859e2f1c3c3fa" and
             len(json.loads(b)["checks"])==134 and git(source,"rev-parse",f"{MAIN}:{MANIFEST}")==git(source,"rev-parse",f"{SOURCE}:{MANIFEST}"),"locked-gate-manifest")
        sys.path.insert(0,str(source/".github/tools"))
        from visual_fix_preflight import Blobs,dependency_hash
        with Blobs(source) as db: need(dependency_hash(source,SOURCE,db)[0]==DEP,"render-fingerprint")
        done(lockedGateChecks=134,renderFingerprint=DEP)
        stage="provider-classification"
        if not static_test:
            result=json.loads(sub(source,["/usr/bin/python3","-B",".github/tools/visual_runner_route.py","--release"]).stdout)
            need(result["status"]=="ready" and result["provider"] in {"aws","azure"},"unqualified-worker")
            report["provider"]=result["provider"]
            done(provider=result["provider"])
        stage="prior-catalog-fails"
        args=["/usr/bin/python3","-B",".github/tools/visual_runner_readiness.py","--head",SOURCE]
        old=json.loads(sub(source,args,code=2).stdout.splitlines()[0])
        need(old["readyForProtectedVerification"] is False and set(old["providers"])=={"aws","azure"} and
             all(x["status"]=="review-visual-inputs-changed" for x in old["providers"].values()),"legacy-catalog-did-not-reproduce")
        done(reason="review-visual-inputs-changed")
        stage="prior-reporting-fails"
        target=source/REGRESSION
        need(not target.exists() and not target.is_symlink(),"regression-path-already-present")
        target.write_bytes(payload[REGRESSION])
        command=["/usr/bin/python3","-B","-m","unittest","discover","-s",".github/tools","-p",target.name]
        negative=sub(source,command,code=1)
        need("FAILED (" in negative.stderr,"legacy-reporting-did-not-reproduce")
        done(reason="reporting-regression-reproduced")
        stage="candidate-catalog-readiness-and-coverage"
        for path in (CATALOG,WORKFLOW):(source/path).write_bytes(payload[path])
        state=set(git(source,"status","--porcelain","--untracked-files=all").splitlines())
        need({x.strip() for x in state}=={"M "+CATALOG,"M "+WORKFLOW,"?? "+REGRESSION},"unexpected-overlay-paths")
        now=json.loads(sub(source,args).stdout.splitlines()[0])
        need(now["readyForProtectedVerification"] is True and all(
             x["status"]=="current-source-signature-still-required" for x in now["providers"].values()),"candidate-not-ready")
        sub(source,["/usr/bin/python3","-B",".github/tools/visual_runner_coverage.py","--head",SOURCE])
        done(profiles=["aws","azure"])
        stage="candidate-workflow-policy-and-reporting"
        need(("woodkill00/base2/.github/actions/provision-media-native@"+ACTION).encode() in payload[WORKFLOW],"wrong-action-pin")
        sub(source,["/usr/bin/python3","-B",".github/tools/visual_workflow_contract.py"])
        q=sub(source,command)
        need("Ran 6 tests" in q.stderr and "OK" in q.stderr,"reporting-test-inventory")
        # The real workflow runs trusted-base script only if the exact path exists.
        need(not git(source,"ls-tree",MAIN,"--",".github/tools/visual_workflow_contract.py"),"unexpected-trusted-base-guard")
        done(reportingTests=6,trustedBaseGuard="absent-as-expected")
        stage="published-verifier-read-only"
        if not static_test:
            need(git(action,"rev-parse","HEAD")==ACTION,"wrong-published-action")
            folder=action/".github/actions/provision-media-native"
            sys.path.insert(0,str(folder))
            selector=runpy.run_path(str(folder/"select-runner.py"))
            seal=runpy.run_path(str(folder/"seal-review.py"))
            # Do not invoke main(): it would write a root-owned receipt.
            actual=selector["observe"]()
            catalog=selector["read_catalog"](source)
            verified=seal["build_receipt"](catalog,actual,selector)
            need(verified["schemaVersion"]==2 and len(verified["reviews"])==2,"protected-read-only-seals")
            active=next(x["seal"]["authorization"] for x in verified["reviews"] if x["profile"]==verified["activeProfile"])
            expected={"aws":50454570815,"azure":50442854182}[report["provider"]]
            need(active["approvalRunId"]==expected,"active-provider-review-mismatch")
            done(approvalRun=expected,verifiedProfiles=2,rootReceiptWritten=False)
        report["status"]="offline-static-fixture-pass" if static_test else "pass"
    except (Blocked,OSError,ValueError,KeyError,IndexError,subprocess.SubprocessError) as e:
        reason=str(e) if isinstance(e,Blocked) and re.fullmatch("[a-z-]{1,90}",str(e)) else type(e).__name__
        report["firstFailure"]=dict(stage=stage,reason=reason)
        print(json.dumps(report["firstFailure"],sort_keys=True),flush=True)
    finally:
        report["durationSeconds"]=round(time.monotonic()-start,2)
        with out.open("x") as f:json.dump(report,f,sort_keys=True)
    return report
if __name__=="__main__":
    root,bundle,action,output=(pathlib.Path(a).resolve(strict=i!=3) for i,a in enumerate(sys.argv[1:]))
    result=run(root,bundle,action,output)
    raise SystemExit(0 if result["status"]=="pass" else 2)
