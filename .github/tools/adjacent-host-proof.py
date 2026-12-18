"""Project allowlisted runtime proofs and first native cause before optional artifacts."""
from __future__ import annotations
import hashlib,json,re,sys
from pathlib import Path

HOST_KEYS={"browserVersion","platform","architecture","kernel","node","runnerImage","runnerVersion","fontsHash"}
HEX=re.compile(r"[a-f0-9]{64}")
SAFE=re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._+-]{0,95}")
ANSI=re.compile(rb"\x1b\[[0-?]*[ -/]*[@-~]")
MAX_LOG=2*1024*1024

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
            row=json.loads(line[len(marker):])
            enc=row["serializedPreimage"]
            h=row["environmentHash"]
            if set(row)!={"schemaVersion","environmentHash","serializedPreimage"} or row["schemaVersion"]!=1 or len(enc.encode())>4096 or hashlib.sha256(enc.encode()).hexdigest()!=h:
                continue
            pre=json.loads(enc); rt=pre["runtime"]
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
    if group == "webkit":
        if suite != "workspace" or len(extra) != 1 or extra[0] not in {"7.0.0-1018-aws","7.0.0-1020-azure"}:
            raise SystemExit(2)
    elif extra:
        raise SystemExit(2)
    if suite not in {"journeys","volcano","workspace"} or group not in {"chromium","other","webkit"} or not re.fullmatch(r"(?:0|[1-9][0-9]{0,2})",code) or int(code)>255:
        raise SystemExit(2)
    result=project(read(Path(log)),suite,group,int(code),extra[0] if extra else None)
    abbreviated={k:v for k,v in result.items() if k!="runtimeEvidence"}
    print("adjacent-safe-first "+json.dumps({**abbreviated,"runtimeProofs":len(result["runtimeEvidence"])},sort_keys=True),file=sys.stderr,flush=True)
    print(json.dumps(result,sort_keys=True))
