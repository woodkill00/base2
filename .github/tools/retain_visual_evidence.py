#!/usr/bin/env python3
"""Retain explicitly selected before/after PNGs as authenticated ciphertext only."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tarfile
import tempfile

MAX_IMAGE = 12 * 1024 * 1024
MAX_TOTAL = 96 * 1024 * 1024
MAX_IMAGES = 24
VALID_PNG = b"\x89PNG\r\n\x1a\n"
CASE = r"[a-z0-9][a-z0-9-]{0,63}"


def run(*argv):
    return subprocess.run(argv, check=True, input=None, capture_output=True, timeout=45).stdout


def validate_certificate(cert, pin):
    if not re.fullmatch(r"[a-f0-9]{64}", pin) or not cert.is_file() or cert.is_symlink():
        raise ValueError("visual-review-recipient-not-configured")
    if cert.stat().st_size > 16384 or cert.read_bytes().count(b"-----BEGIN CERTIFICATE-----") != 1:
        raise ValueError("invalid-visual-review-recipient")
    der = run("openssl", "x509", "-in", str(cert), "-outform", "DER")
    if hashlib.sha256(der).hexdigest() != pin:
        raise ValueError("visual-review-recipient-fingerprint-mismatch")
    run("openssl", "x509", "-in", str(cert), "-checkend", "3600", "-noout")


def read_image(root, rel):
    if not re.fullmatch(r"[A-Za-z0-9_./-]{1,300}\.png", rel) or any(
        part in {"", ".", ".."} for part in rel.split("/")
    ):
        raise ValueError("invalid-evidence-path")
    p = root / rel
    if p.resolve(strict=True) != p:
        raise ValueError("linked-evidence-path")
    fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        s = os.fstat(f.fileno())
        if not stat.S_ISREG(s.st_mode) or s.st_nlink != 1 or not 0 < s.st_size <= MAX_IMAGE:
            raise ValueError("unsafe-evidence-image-size-or-type")
        data = f.read(MAX_IMAGE + 1)
    if len(data) != s.st_size or not data.startswith(VALID_PNG):
        raise ValueError("invalid-png-evidence")
    return data


def prepare_pairs(root, pairs, *, allow_partial=False):
    if not isinstance(pairs, dict) or not 0 < len(pairs) <= MAX_IMAGES // 2:
        raise ValueError("invalid-visual-inventory")
    hashes = {}
    files = {}
    seen = set()
    missing = []
    total = 0
    for name, pair in sorted(pairs.items()):
        if not re.fullmatch(CASE, name) or not isinstance(pair, dict) or set(pair) != {"expected", "actual"}:
            raise ValueError("invalid-visual-pair")
        for role in ("expected", "actual"):
            rel = pair[role]
            if not isinstance(rel, str) or rel in seen:
                raise ValueError("duplicate-visual-path")
            seen.add(rel)
            try:
                data = read_image(root, rel)
            except FileNotFoundError:
                if not allow_partial or role != "actual":
                    raise
                missing.append(f"{name}-{role}.png")
                continue
            total += len(data)
            if total > MAX_TOTAL:
                raise ValueError("visual-evidence-byte-budget")
            filename = f"{name}-{role}.png"
            files[filename] = data
            hashes[filename] = hashlib.sha256(data).hexdigest()
    return files, hashes, missing


def seal(root, cert, pin, output, pairs, run_id, attempt, commit, tree, profile, *, allow_partial=False):
    validate_certificate(cert, pin)
    if (not re.fullmatch(r"[0-9]{1,20}", run_id) or not re.fullmatch(r"[1-9][0-9]{0,3}", attempt)
        or not all(re.fullmatch(r"[0-9a-f]{40}", x) for x in (commit, tree)) or profile not in {"aws", "azure"}):
        raise ValueError("invalid-visual-provenance")
    if not output.is_absolute() or output.parent.resolve() != output.parent or output.suffix != ".cms" or output.exists():
        raise ValueError("unsafe-encrypted-output")
    files, hashes, missing = prepare_pairs(root, pairs, allow_partial=allow_partial)
    manifest = {"schemaVersion":1,"run":run_id,"attempt":attempt,"commit":commit,"tree":tree,
                "profile":profile,"recipientSha256":pin,"imageSha256":hashes,"missingImages":missing}
    files["manifest.json"] = (json.dumps(manifest, sort_keys=True, separators=(",",":"))+"\n").encode()
    with tempfile.TemporaryDirectory(prefix="visual-retention-", dir=output.parent) as name:
        tar = Path(name) / "capture.tar"
        encrypted = Path(name) / "capture.cms"
        with tarfile.open(tar, "w", format=tarfile.USTAR_FORMAT) as archive:
            for file, data in sorted(files.items()):
                item = tarfile.TarInfo(file)
                item.size = len(data)
                item.mode = 0o600
                archive.addfile(item, io.BytesIO(data))
        run("openssl","cms","-encrypt","-binary","-aes-256-gcm","-in",str(tar),"-outform","DER",
            "-out",str(encrypted),str(cert))
        if not encrypted.is_file() or encrypted.stat().st_size <= 0:
            raise ValueError("empty-visual-ciphertext")
        encrypted.chmod(0o600)
        os.link(encrypted, output, follow_symlinks=False)
    with output.open("rb") as f:
        digest = hashlib.file_digest(f,"sha256").hexdigest()
    return {"status":"encrypted-partial" if missing else "encrypted","imageCount":len(hashes),"missingImages":missing,"ciphertextSha256":digest}


def main():
    os.umask(0o077)
    cmd = argparse.ArgumentParser()
    cmd.add_argument("--cert",type=Path,required=True)
    cmd.add_argument("--pin",required=True)
    cmd.add_argument("--preflight",action="store_true")
    cmd.add_argument("--allow-missing-actual",action="store_true")
    for key in ("root","pairs","output","run","attempt","commit","tree","profile"):
        cmd.add_argument("--"+key)
    opt=cmd.parse_args()
    try:
        if opt.preflight:
            validate_certificate(opt.cert,opt.pin)
            result={"status":"recipient-verified"}
        else:
            if not all(getattr(opt,k) for k in ("root","pairs","output","run","attempt","commit","tree","profile")):
                raise ValueError("missing-capture-inventory")
            inv=Path(opt.pairs)
            if inv.is_symlink() or not inv.is_file() or inv.stat().st_size>8192:
                raise ValueError("unsafe-capture-inventory")
            result=seal(Path(opt.root).resolve(strict=True),opt.cert,opt.pin,Path(opt.output),
                        json.loads(inv.read_text()),opt.run,opt.attempt,opt.commit,opt.tree,opt.profile,allow_partial=opt.allow_missing_actual)
        print(json.dumps(result))
    except (ValueError,OSError,subprocess.SubprocessError,TypeError) as exc:
        reason=str(exc) if isinstance(exc,ValueError) and re.fullmatch(r"[a-z0-9-]{1,80}",str(exc)) else "visual-evidence-collection-or-encryption-failed"
        print(json.dumps({"status":"evidence-incomplete","reason":reason}))
        raise SystemExit(2)


if __name__=="__main__":
    main()
