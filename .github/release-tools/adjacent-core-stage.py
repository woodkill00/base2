"""Stage only the exact locked Playwright Core package, with no lifecycle hooks."""
import argparse, base64, hashlib, json, os, re, shutil, tarfile
from pathlib import Path, PurePosixPath

PACKAGE = "playwright-core"
VERSION = "1.58.2"
SRI = "sha512-yZkEtftgwS8CsfYo7nm0KE8jsvm6i/PTgVtB8DL726wNf6H2IMsDuxCpJj59KDaxCtSnrWan2AeDqM7JBaultg=="
MEMBER_LIMIT = 4096
ARCHIVE_LIMIT = 32*1024*1024
FILE_LIMIT = 40*1024*1024
TOTAL_LIMIT = 120*1024*1024


def stage(archive, out, sri=SRI, enforce_owner=True):
    archive=Path(archive)
    out=Path(out)
    if not archive.is_file() or archive.is_symlink() or not 0 < archive.stat().st_size <= ARCHIVE_LIMIT:
        raise ValueError("invalid-adjacent-core-archive")
    if out.exists() or out.is_symlink() or not out.is_absolute() or out.parent.resolve()!=out.parent:
        raise ValueError("invalid-adjacent-core-destination")
    if enforce_owner:
        if os.getuid()!=0 or any(p.stat().st_uid!=0 or p.stat().st_mode & 0o022 for p in [out.parent,*out.parent.parents]):
            raise ValueError("adjacent-core-destination-not-protected")
        if archive.stat().st_uid!=0 or archive.stat().st_mode & 0o022:
            raise ValueError("adjacent-core-archive-not-protected")
    with archive.open('rb') as stream:
        actual="sha512-"+base64.b64encode(hashlib.file_digest(stream,'sha512').digest()).decode('ascii')
        if actual!=sri:
            raise ValueError("adjacent-core-lock-digest-mismatch")
        stream.seek(0)
        with tarfile.open(fileobj=stream,mode='r:gz') as tar:
            files={}
            paths=set()
            size=0
            for row in tar:
                parts=row.name.split("/")
                if (not re.fullmatch(r"[A-Za-z0-9._@+/-]{1,300}",row.name) or
                    not parts or parts[0]!="package" or any(s in ("",".","..") for s in parts) or
                    not (row.isfile() or row.isdir())):
                    raise ValueError("invalid-adjacent-core-member")
                rel=PurePosixPath(*parts[1:])
                if rel in paths or len(paths)>=MEMBER_LIMIT:
                    raise ValueError("invalid-adjacent-core-member-inventory")
                paths.add(rel)
                if row.isfile():
                    if not parts[1:] or not 0<=row.size<=FILE_LIMIT or any(p in files for p in rel.parents):
                        raise ValueError("invalid-adjacent-core-file")
                    size+=row.size
                    if size>TOTAL_LIMIT:
                        raise ValueError("adjacent-core-expansion-bound")
                    files[rel]=row
            if any(any(p in files for p in name.parents) for name in paths):
                raise ValueError("adjacent-core-path-conflict")
            pkg=files.get(PurePosixPath("package.json"))
            if not pkg or pkg.size>32768:
                raise ValueError("missing-adjacent-core-identity")
            info=json.load(tar.extractfile(pkg))
            if info.get('name')!=PACKAGE or info.get('version')!=VERSION:
                raise ValueError("wrong-adjacent-core-identity")
            out.mkdir(mode=0o755)
            for name,row in sorted(files.items()):
                target=out.joinpath(*name.parts)
                target.parent.mkdir(mode=0o755,parents=True,exist_ok=True)
                with tar.extractfile(row) as src,target.open("xb") as dst:
                    shutil.copyfileobj(src,dst)
                    if dst.tell()!=row.size:
                        raise ValueError("short-adjacent-core-member")
                target.chmod(0o755 if row.mode & 0o100 else 0o644)
    print("Exact locked Playwright Core package staged without lifecycle scripts.")


if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument("archive",type=Path)
    ap.add_argument("output",type=Path)
    args=ap.parse_args()
    try:
        stage(args.archive,args.output)
    except (OSError,ValueError,tarfile.TarError) as e:
        message=str(e)
        print("::error::Protected Playwright Core staging blocked: "+(message if re.fullmatch(r"[a-z-]{10,65}",message) else type(e).__name__))
        raise SystemExit(2) from None
