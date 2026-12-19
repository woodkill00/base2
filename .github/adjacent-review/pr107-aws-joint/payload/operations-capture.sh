set -euo pipefail
report="${BASE2_OPS_PRIVATE:?}/evidence.jsonl"
receipt=specs/106-production-readiness-program/operations-visual-runner.json
before="$(sha256sum -- "$receipt")"
[[ "$GITHUB_RUN_ID" =~ ^[0-9]+$ && "$GITHUB_RUN_ATTEMPT" =~ ^[0-9]+$ ]]
out=".artifacts/adjacent-native-chromium/$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT/operations"
cleanup() {
  local intended=".artifacts/adjacent-native-chromium/$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT/operations"
  if [[ "$out" != "$intended" || -L "$out" ]]; then
    printf '::error::Operations local cleanup path refused\n' >&2
    return 1
  fi
  if [[ -d "$out" ]]; then
    local resolved root
    resolved=$(realpath -e -- "$out") || return 1
    root=$(pwd -P) || return 1
    [[ "$resolved" == "$root/$intended" ]] || return 1
    find -P "$out" -depth -mindepth 1 -delete || return 1
    rmdir -- "$out" || return 1
  fi
  printf 'Operations local private outputs cleaned\n'
}
finish() {
  local original=$?
  trap - EXIT
  if ! cleanup; then
    printf '::error::Operations local evidence cleanup failed\n' >&2
    if (( original == 0 )); then original=2; fi
  fi
  exit "$original"
}
trap finish EXIT
rc=0
/var/lib/base2-adjacent-tools/bin/adjacent-native-launcher --capture operations-frontend | tee "$report" || rc=$?
summary_rc=0
python3 .github/tools/operations_native_summary.py "$out/results.private.json" | tee -a "$report" || summary_rc=$?
binding_rc=0
python3 - "$out" <<'DIALOG_BINDING' | tee -a "$report" || binding_rc=$?
import hashlib,json,os,pathlib,platform,re,subprocess,sys
def need(ok):
    if not ok: raise ValueError("incomplete-or-invalid-dialog-binding")
def sha(raw): return hashlib.sha256(raw).hexdigest()
def digest(v): return isinstance(v,str) and re.fullmatch(r"[a-f0-9]{64}",v)
def pairs(ls):
    result={}
    for k,v in ls:
        need(k not in result)
        result[k]=v
    return result
def parse(x): return json.loads(x,object_pairs_hook=pairs,parse_constant=lambda _:need(False))
def read(p,cap,root):
    need(p.resolve()==p and root in p.parents and p.is_file())
    with p.open("rb") as f: data=f.read(cap+1)
    need(0<len(data)<=cap)
    return data
try:
    root=pathlib.Path(sys.argv[1]).absolute()
    need(root.resolve()==root and root.is_dir())
    hit=list((root/"case-files").glob("**/sequence-operations-cancel.json"))
    need(len(hit)==1)
    raw=read(hit[0],2_000_000,root); rec=parse(raw)
    need(rec["schemaVersion"]==1 and rec["kind"]=="sequence-comparison")
    head,tree=(subprocess.check_output(("git","rev-parse",r),text=True).strip() for r in ("HEAD","HEAD^{tree}"))
    run,attempt=(os.environ[k] for k in ("GITHUB_RUN_ID","GITHUB_RUN_ATTEMPT"))
    need((rec["sourceCommit"],rec["sourceTree"],rec["runId"],rec["attempt"])==(head,tree,run,attempt))
    binding=rec["binding"]
    need((binding["project"],binding["state"],binding["target"],binding["fixtureVersion"])==
         ("chromium-high-contrast","operations-cancel","dialog","synthetic-v1"))
    names=("routeStateHash","environmentHash","dependencyHash")
    hashes={k:binding[k] for k in names}
    need(all(digest(v) for v in hashes.values()))
    need(hashes["dependencyHash"]=="e14ec23a59d7dda04d0f30555e8a7d2789ac98ac97dd82c04e4aa437424d02b2")
    need(binding["pixelPolicy"]=={"threshold":0.2,"maxDiffPixelRatio":0.02})
    need(type(binding["schedule"]) is list and 0<len(binding["schedule"])<=256)
    log=read(root/"native.private.log",4_000_000,root)
    found=set()
    for ln in log.splitlines():
        m=re.search(rb'sequence-environment-evidence (\{.*\})(?:\x1b\[[0-9;]*m)?$',ln)
        if not m: continue
        need(len(m[1])<=8192)
        val=parse(m[1])
        if val["environmentHash"]!=hashes["environmentHash"]: continue
        need(val["schemaVersion"]==1 and set(val)=={"schemaVersion","environmentHash","serializedPreimage"})
        pre=val["serializedPreimage"].encode()
        need(len(pre)<=4096 and sha(pre)==hashes["environmentHash"])
        found.add(pre)
    need(len(found)==1)
    runtime=parse(found.pop())["runtime"]
    expect={"kernel":platform.release(),"runnerImage":os.environ["ImageOS"],
            "runnerVersion":os.environ["ImageVersion"],"architecture":"x64",
            "platform":"linux","browserVersion":"159.0.8154.58"}
    need(all(runtime[k]==v for k,v in expect.items()) and digest(runtime["fontsHash"]))
    need(runtime["kernel"]=="7.0.0-1018-aws" and expect["runnerVersion"]=="20261129.29.1")
    need(re.fullmatch(r"v?24\.20\.0",runtime["node"]) is not None)
    manifest=rec["referenceManifestSha256"]
    need(manifest is None or digest(manifest))
    reason=rec["manifestError"]
    need(reason in {None,"invalid-reference-set","missing-reference-set"})
    need(type(rec["complete"]) is bool)
    # Compare to the existing exact-provider reference, without changing the
    # native result or claiming a pixel-tolerance pass on a non-identical PNG.
    need(reason in {None,"invalid-reference-set"} and rec["complete"] is True)
    workspace=pathlib.Path.cwd().resolve()
    refs=workspace/".github/visual-references/operations-chrome159"
    key=f"sequence-operations-cancel-env-{hashes['environmentHash']}-chromium-high-contrast-linux"
    manifest_path=refs/(key+".json")
    review_path=refs/(key+".review.json")
    expected_path="../.github/visual-references/operations-chrome159/"+key+".json"
    need(rec["referenceManifest"]==expected_path)
    manifest_bytes=read(manifest_path,32768,workspace)
    review_bytes=read(review_path,32768,workspace)
    need(sha(manifest_bytes)==manifest)
    approved=parse(manifest_bytes)
    review=parse(review_bytes)
    canonical=lambda v: json.dumps(v,sort_keys=True,separators=(",",":"),allow_nan=False).encode()
    ab=approved["binding"]
    need(ab["pixelPolicy"]==binding["pixelPolicy"])
    delta=sorted(k for k in set(ab)|set(binding) if k not in ab or k not in binding or ab[k]!=binding[k])
    need(delta==(["dependencyHash"] if reason else []))
    need(review["schemaVersion"]==approved["schemaVersion"]==1 and review["decision"]=="approved-sequence")
    need(review["bindingSha256"]==sha(canonical(ab)) and review["imagesSha256"]==sha(canonical(approved["images"])))
    need(approved["review"]["recordSha256"]==sha(review_bytes))
    need(all(approved["review"][k]==review[k] for k in ("sourceCommit","sourceTree")))
    need(review["limitations"]=="captured neutral state only; unrelated overlays and states excluded")
    # The same immutable Playwright Core matcher used by native toMatchSnapshot.
    # Input bytes stay inside the worker; comparator text and diff never leave memory.
    node=r"""
    const fs = require('node:fs');
    const root = '/var/lib/base2-adjacent-tools/playwright-core';
    try {
      if (process.version !== 'v24.20.0' ||
          require(root + '/package.json').version !== '1.58.2') process.exit(4);
      const input = fs.readFileSync(0);
      const len = input.readUInt32BE(0);
      if (len < 24 || len > 28*1024*1024 || input.length-len-4 < 24 ||
          input.length-len-4 > 28*1024*1024) process.exit(4);
      const compare = require(root + '/lib/utils.js').getComparator('image/png');
      const result = compare(input.subarray(4, 4+len), input.subarray(4+len),
          {threshold: 0.2, maxDiffPixelRatio: 0.02});
      process.stdout.write(result === null ? 'within' : 'outside');
    } catch { process.exit(4); }
    """
    def image(p,root,want):
        data=read(p,28*1024*1024,root)
        need(len(data)>=24 and data[:16]==b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" and sha(data)==want)
        width=int.from_bytes(data[16:20],"big")
        height=int.from_bytes(data[20:24],"big")
        need(1<=width<=4096 and 1<=height<=4096 and width*height<=4_194_304)
        return data
    def compare_png(a,b):
        p=subprocess.run(("/var/lib/base2-release-tools/node/bin/node","--eval",node),
             input=len(a).to_bytes(4,"big")+a+b,
             stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
             env={"PATH":"/usr/bin:/bin","LANG":"C"},timeout=20,check=True)
        need(p.stdout in {b"within",b"outside"})
        return p.stdout==b"within"
    labels=("overview","000")
    need(type(rec["results"]) is list and type(approved["images"]) is list and len(rec["results"])==len(approved["images"])==2)
    frame_evidence=[]
    for i,label in enumerate(labels):
        name=f"sequence-operations-cancel-{label}"
        actual=rec["results"][i]["actual"]
        item=rec["results"][i]
        reference=approved["images"][i]
        need(item["label"]==label and type(item["index"]) is int and item["index"]==i)
        need(actual["file"]==name+"-actual.png" and reference["name"]==name+".png")
        need(type(actual["bytes"]) is int and 24<=actual["bytes"]<=28*1024*1024)
        need(digest(actual["sha256"]) and digest(reference["sha256"]))
        need(item["status"] in ({reason} if reason else {"matched","mismatch"}))
        actual_bytes=image(hit[0].parent/actual["file"],root,actual["sha256"])
        approved_bytes=image(refs/(name+"-chromium-high-contrast-linux.png"),workspace,reference["sha256"])
        need(len(actual_bytes)==actual["bytes"])
        within=compare_png(actual_bytes,approved_bytes)
        frame_evidence.append({"label":label,"actualSha256":actual["sha256"],
            "approvedSha256":reference["sha256"],"byteIdentical":actual["sha256"]==reference["sha256"],
            "withinUnchangedTolerance":within})
    need(hashes["environmentHash"]=="099360a9959ee25205f3b4de1a038e61209de930ab4f999ccbed60b8b9770544")
    need(hashes["dependencyHash"]=="e14ec23a59d7dda04d0f30555e8a7d2789ac98ac97dd82c04e4aa437424d02b2")
    need(manifest=="03a9c3a14f1dc82eb3497df5f5148d05c23f207e914b17327fd6afab3c8adc60")
    need([f["label"] for f in frame_evidence]==["overview","000"])
    comparison="within-unchanged-tolerance" if all(row["withinUnchangedTolerance"] for row in frame_evidence) else "outside-unchanged-tolerance"
    schedule=json.dumps(binding["schedule"],sort_keys=True,separators=(",",":"),allow_nan=False).encode()
    print(json.dumps(dict(stage="operations-dialog-binding",sourceCommit=head,sourceTree=tree,runId=run,
        attempt=attempt,project="chromium-high-contrast",state="operations-cancel",target="dialog",
        sequenceReceiptSha256=sha(raw),nativeLogSha256=sha(log),scheduleSha256=sha(schedule),
        scheduleRows=len(binding["schedule"]),referenceManifestSha256=manifest,manifestError=reason,
        complete=rec["complete"],runtime={**expect,"node":runtime["node"],"fontsHash":runtime["fontsHash"]},
        bindingSha256=sha(canonical(binding)),referenceBindingDrift=delta,
        approvedImageComparison=comparison,frames=frame_evidence,
        **hashes),separators=(",",":")))
    if comparison!="within-unchanged-tolerance" or any(row["status"]=="mismatch" for row in rec["results"]):
        raise SystemExit(3)
except (KeyError,ValueError,TypeError,OSError,AttributeError,UnicodeError,RecursionError,subprocess.SubprocessError):
    print('{"stage":"operations-dialog-binding","status":"evidence-missing-or-invalid"}')
    raise SystemExit(2) from None
DIALOG_BINDING
if (( summary_rc == 0 && binding_rc != 0 )); then summary_rc=$binding_rc; fi
after="$(sha256sum -- "$receipt")"
test "$before" = "$after"
test "$(git rev-parse --is-shallow-repository)" = false
git diff --quiet HEAD -- .github/visual-references react-app/e2e/operations "$receipt"
if (( rc != 0 )); then exit "$rc"; fi
exit "$summary_rc"
