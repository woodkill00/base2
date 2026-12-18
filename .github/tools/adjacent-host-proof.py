"""Project allowlisted runtime proofs and first native cause before optional artifacts."""
from __future__ import annotations
import hashlib,json,re,sys
from pathlib import Path

HOST_KEYS={"browserVersion","platform","architecture","kernel","node","runnerImage","runnerVersion","fontsHash"}
HEX=re.compile(r"[a-f0-9]{64}")
SAFE=re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._+-]{0,95}")
ANSI=re.compile(rb"\x1b\[[0-?]*[ -/]*[@-~]")
MAX_LOG=2*1024*1024

def closed_preimage(pre):
    optional={"browser","locale","timezone","touch","colorScheme","forcedColors","deviceScaleFactor"}
    if not isinstance(pre,dict) or not {"environment","runtime"}<=set(pre)<=optional|{"environment","runtime"}:
        return False
    e=pre["environment"]
    locale=r"[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*"
    if not isinstance(e,dict) or set(e)!={"lang","dir","fontSize","forced","light","motion","layout"}:
        return False
    def token(value,pattern,limit):
        return isinstance(value,str) and len(value)<=limit and re.fullmatch(pattern,value) is not None
    if not (token(e["lang"],locale,35) and e["dir"] in ("","ltr","rtl")
            and token(e["fontSize"],r"[0-9]{1,4}(?:\.[0-9]{1,8})?px",20)
            and all(type(e[k]) is bool for k in ("forced","light","motion"))
            and e["layout"] in (None,"off","sides","bottom")):
        return False
    checks={"browser":("chromium","firefox","webkit"),"timezone":("UTC",),
            "colorScheme":("dark","light","no-preference",None),"forcedColors":("active","none",None)}
    return (all(k not in pre or pre[k] in allowed for k,allowed in checks.items())
            and ("touch" not in pre or type(pre["touch"]) is bool)
            and ("locale" not in pre or token(pre["locale"],locale,35))
            and ("deviceScaleFactor" not in pre or type(pre["deviceScaleFactor"]) in (int,float)
                 and 0<pre["deviceScaleFactor"]<=8))

def no_duplicates(pairs):
    out={}
    for k,v in pairs:
        if k in out:
            raise ValueError("duplicate-proof-key")
        out[k]=v
    return out

def rows(raw,engine_group,selected_kernel=None):
    observed={}
    allowed={"chromium":{"159.0.8154.58"},"firefox":{"146.0.1"},"webkit":{"26.0"}}
    for physical in raw.splitlines():
        if len(physical)>12000:
            continue
        line=ANSI.sub(b"",physical).lstrip()
        marker=b"sequence-environment-evidence "
        if not line.startswith(marker):
            continue
        try:
            row=json.loads(line[len(marker):],object_pairs_hook=no_duplicates)
            enc=row["serializedPreimage"]
            h=row["environmentHash"]
            if set(row)!={"schemaVersion","environmentHash","serializedPreimage"} or row["schemaVersion"]!=1 or len(enc.encode())>4096 or hashlib.sha256(enc.encode()).hexdigest()!=h:
                continue
            pre=json.loads(enc,object_pairs_hook=no_duplicates)
            if not closed_preimage(pre):
                continue
            rt=pre["runtime"]
            if set(rt)!=HOST_KEYS or not all(isinstance(v,str) and SAFE.fullmatch(v) for v in rt.values()) or not HEX.fullmatch(rt["fontsHash"]):
                continue
            engine=pre.get("browser")
            if engine is None and engine_group=="chromium":
                engine="chromium"
            # Workspace uses a Playwright device preset, so the serialized
            # browser can be absent. Only a separately validated WebKit-only
            # inventory is allowed to fill that field for reporting. The hashed
            # preimage itself stays byte-identical.
            if engine_group == "webkit":
                if engine not in (None, "webkit") or rt["kernel"] != selected_kernel:
                    continue
                engine = "webkit"
            if engine not in allowed or rt["browserVersion"] not in allowed[engine]:
                continue
            if (engine_group=="chromium")!=(engine=="chromium"):
                continue
            if (rt["platform"],rt["architecture"],rt["node"],rt["runnerImage"],rt["runnerVersion"])!=("linux","x64","v24.20.0","ubuntu24","20261129.29.1") or rt["kernel"] not in {"7.0.0-1018-aws","7.0.0-1020-azure"}:
                continue
            evidence={"engine":engine,"runtimeFields":rt}
            if selected_kernel is not None:
                if rt["kernel"] != selected_kernel:
                    continue
                evidence["serializedPreimage"]=enc
            observed.setdefault(h, evidence)
        except (ValueError,TypeError,KeyError,AttributeError,RecursionError):
            continue
    return [{"environmentHash":k,**v} for k,v in sorted(observed.items())][:240]

def read(path):
    if not path.is_file() or path.is_symlink():
        return b""
    with path.open("rb") as f:
        raw=f.read(MAX_LOG+1)
    return raw if len(raw)<=MAX_LOG else b""

def project(raw,suite,group,code,selected_kernel=None):
    from run_evidence import NativeEvidence
    c=NativeEvidence(workspace=suite=="workspace")
    c.feed(raw+b"\n")
    # Use classifier state rather than its printer so exit status remains the
    # observed lane wrapper status, not an invented inner child exit.
    return {"suite":suite,"engineGroup":group,"wrapperExit":code,"case":c.case,
            "firstObservedCause":c.cause or ("none-observed" if code==0 else "first-cause-unavailable"),
            "runtimeEvidence":rows(raw,group,selected_kernel)}

if __name__=="__main__":
    suite,group,log,code,*extra=sys.argv[1:]
    kernels={"7.0.0-1018-aws","7.0.0-1020-azure"}
    if (extra and (len(extra)!=1 or extra[0] not in kernels)
            or group=="webkit" and (suite!="workspace" or len(extra)!=1)):
        raise SystemExit(2)
    if suite not in {"journeys","volcano","workspace"} or group not in {"chromium","other","webkit"} or not re.fullmatch(r"(?:0|[1-9][0-9]{0,2})",code) or int(code)>255:
        raise SystemExit(2)
    raw=read(Path(log))
    result=project(raw,suite,group,int(code),extra[0] if extra else None)
    if extra:
        proof_status=("missing-or-oversize-native-log" if not raw else
                      "verified-runtime-records" if result["runtimeEvidence"] else "no-valid-runtime-records")
        result["runtimeProofStatus"]=proof_status
    abbreviated={k:v for k,v in result.items() if k!="runtimeEvidence"}
    print("adjacent-safe-first "+json.dumps({**abbreviated,"runtimeProofs":len(result["runtimeEvidence"])},sort_keys=True),file=sys.stderr,flush=True)
    print(json.dumps(result,sort_keys=True))
