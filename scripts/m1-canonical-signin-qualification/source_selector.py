"""Source-only selective extraction from an already present, verified Git tree."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path, PurePosixPath
import re
import select
import stat
import subprocess
from time import monotonic

APP = "0d970ccecc97e8783e28e5e7273431723f0f1285"
TREE = "77f02b5b1a571c56b8c3699a2ef9bdf6723fdc57"
PARENT = "5950da014f14f935c31727b590d5cd687897e554"
COUNT = 616
SIZE = 4_455_271
MAX_OBJECT = 360_279
EXPECTED_MANIFEST = "d1d88bbf19235293919345b8c35e35a0f25219faa1e7025af856797ec090dc90"
PREFIX = ("api/", "django/", "react-app/patches/")
SINGLETON = tuple(["react-app/.npmrc","postgres/bootstrap-workspace-role.sh","react-app/package-lock.json","react-app/package.json","react-app/scripts/apply-tooling-compatibility.cjs","react-app/scripts/tooling-compatibility.json","scripts/config/site-wizard-native-images.json","scripts/python/create_base2_site.py","scripts/python/module_registry.py","scripts/python/site_manifest.py","scripts/python/site_wizard_native_acceptance.py","scripts/python/site_wizard_native_preload.py","scripts/python/site_wizard_preview.py","scripts/python/site_wizard_profile.py","scripts/python/site_wizard_runner.py","scripts/python/validate_generated_site.py"])
OID = re.compile(rb"[0-9a-f]{40}")
SAFE_MODE = {b"100644": 0o644, b"100755": 0o755}
SAFE = frozenset({"source_selector_env","source_selector_inventory","source_selector_shape",
    "source_selector_mode","source_selector_manifest","source_selector_blob_kind",
    "source_selector_blob_digest","source_selector_blob_size","source_selector_io"})


class SourceFailure(RuntimeError):
    def __init__(self, code):
        super().__init__(code if code in SAFE else "source_selector_io")
        self.code = code if code in SAFE else "source_selector_io"


def require(ok, code):
    if not ok:
        raise SourceFailure(code)


def git_command(source, *tail):
    return ["git","-C",str(source),"-c","protocol.allow=never","-c","core.hooksPath=/dev/null",
        "-c","core.fsmonitor=false","-c","submodule.recurse=false",*tail]


def restricted_environment(env):
    safe = {k:env[k] for k in ("PATH","HOME") if k in env}
    require(len(safe)==2, "source_selector_env")
    safe.update(GIT_NO_LAZY_FETCH="1",GIT_CONFIG_NOSYSTEM="1",
                GIT_OPTIONAL_LOCKS="0",GIT_TERMINAL_PROMPT="0")
    return safe


def parse_tree(raw, *, prefix=PREFIX, singleton=SINGLETON, manifest=EXPECTED_MANIFEST, count=COUNT):
    require(type(raw) is bytes and len(raw)<=1_048_576 and raw.endswith(b"\0"),"source_selector_inventory")
    entries={}
    for rec in raw[:-1].split(b"\0"):
        left,sep,name=rec.partition(b"\t")
        require(sep==b"\t" and len(left.split(b" "))==3,"source_selector_shape")
        mode,kind,oid=left.split(b" ")
        require(mode in SAFE_MODE and kind==b"blob" and bool(OID.fullmatch(oid)),"source_selector_mode")
        require(all(c>=32 and c!=127 for c in name) and b"\\" not in name,"source_selector_shape")
        try:
            path=name.decode("utf-8","strict")
        except UnicodeError:
            raise SourceFailure("source_selector_shape") from None
        parsed=PurePosixPath(path)
        require(not parsed.is_absolute() and parsed.as_posix()==path
                and not any(x in {".","..",".git"} for x in parsed.parts)
                and (path in singleton or any(path.startswith(base) for base in prefix))
                and path not in entries,"source_selector_shape")
        entries[path]=(mode,oid)
    require(len(entries)==count and all(n in entries for n in singleton)
            and all(any(p.startswith(base) for p in entries) for base in prefix),"source_selector_inventory")
    ordered=sorted(entries, key=lambda x:x.encode("utf-8"))
    require(not any(str(parent) in entries for p in ordered for parent in PurePosixPath(p).parents),
            "source_selector_shape")
    material=b"".join(mode+b" "+oid+b"\t"+path.encode()+b"\n"
                  for path in ordered for mode,oid in [entries[path]])
    require(hashlib.sha256(material).hexdigest()==manifest,"source_selector_manifest")
    return [(path,*entries[path]) for path in ordered]


def selected_rows(source, env):
    args=git_command(source,"ls-tree","--full-tree","-r","-z",APP,"--",
                    *[x.rstrip("/") for x in PREFIX],*SINGLETON)
    result=subprocess.run(args,env=restricted_environment(env),stdin=subprocess.DEVNULL,
          check=False,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=15)
    require(result.returncode==0,"source_selector_inventory")
    return parse_tree(result.stdout)


def stream_blobs(source, env, rows, sink, *, maximum=MAX_OBJECT, total_limit=SIZE):
    """Read immutable native Git objects into a sink; no worktree assumptions."""
    proc=subprocess.Popen(git_command(source,"cat-file","--batch"),env=restricted_environment(env),
          bufsize=0,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
    deadline=monotonic()+75
    budget=total_limit
    def take(n):
        result=bytearray()
        while len(result)<n:
            remaining=deadline-monotonic()
            require(remaining>0 and select.select([proc.stdout],[],[],remaining)[0],"source_selector_io")
            chunk=os.read(proc.stdout.fileno(),n-len(result))
            require(chunk,"source_selector_io")
            result.extend(chunk)
        return bytes(result)
    try:
        for name,mode,oid in rows:
            n=proc.stdin.write(oid+b"\n")
            require(n==41,"source_selector_io")
            header=bytearray()
            while len(header)<96 and not header.endswith(b"\n"):
                header.extend(take(1))
            parts=bytes(header).rstrip(b"\n").split(b" ")
            require(len(parts)==3 and parts[:2]==[oid,b"blob"] and parts[2].isdigit()
                    and header.endswith(b"\n"),"source_selector_blob_kind")
            size=int(parts[2])
            require(size<=maximum and size<=budget,"source_selector_blob_size")
            body=take(size)
            require(take(1)==b"\n" and
                hashlib.sha1(b"blob "+str(size).encode()+b"\0"+body).hexdigest().encode()==oid,
                "source_selector_blob_digest")
            budget-=size
            sink(name, SAFE_MODE[mode], body)
        require(budget==0,"source_selector_blob_size")
        proc.stdin.close()
        require(proc.wait(timeout=3)==0,"source_selector_io")
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=3)
        for f in (proc.stdin,proc.stdout):
            if f and not f.closed:
                f.close()


def materialize(source, destination, env):
    """Future opted run only: destination starts absent within an owned 0700 root."""
    entries=selected_rows(source,env)
    p=destination.parent.stat()
    require(p.st_uid==os.geteuid() and not stat.S_IMODE(p.st_mode)&0o077
            and destination.parent.resolve()==destination.parent,"source_selector_env")
    destination.mkdir(mode=0o700,exist_ok=False)
    def create(name, mode, data):
        target=destination/name
        require(target.resolve()==target and target.is_relative_to(destination),"source_selector_shape")
        target.parent.mkdir(parents=True,exist_ok=True)
        with open(target, "xb", opener=lambda x,flags: os.open(x,flags|os.O_NOFOLLOW,0o600)) as fp:
            fp.write(data)
            os.fchmod(fp.fileno(),mode)
    stream_blobs(source,env,entries,create)
    return frozenset(name for name, *_ in entries)
