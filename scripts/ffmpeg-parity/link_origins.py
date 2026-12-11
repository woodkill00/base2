"""Reconcile a link receipt with signed-package origins and source versions."""
import argparse
import json
from pathlib import Path
import re

from link_receipt import digest

NAME = re.compile(r"[A-Za-z0-9_.+-]+")
SHA = re.compile(r"[a-f0-9]{64}")
# Third-party source compiled into the source-built JPEG XL archive closure.
VENDORED = {
    "libhwy.a": ("highway", "1.2.0", "457c891775a7397bdb0376bb1031e6e027af1c48"),
    "libhwy_contrib.a": ("highway", "1.2.0", "457c891775a7397bdb0376bb1031e6e027af1c48"),
}
EXPECTED_ALPINE_ORIGINS = {
    "libffi.a": "libffi", "libpcre2-8.a": "pcre2", "libpixman-1.a": "pixman",
    "libfreetype.a": "freetype", "libbrotlicommon.a": "brotli",
    "libbrotlidec.a": "brotli", "libbrotlienc.a": "brotli",
    "libpng.a": "libpng", "libpng16.a": "libpng",
}
SOURCE_ALIASES = {
    "libopenjp2.a": "libopenjpeg", "libsharpyuv.a": "libwebp",
    "libtheoraenc.a": "libtheora", "libwebpmux.a": "libwebp",
    "libxvidcore.a": "libxvid",
    "libavcodec.a": "ffmpeg", "libavdevice.a": "ffmpeg", "libavfilter.a": "ffmpeg",
    "libavformat.a": "ffmpeg", "libavutil.a": "ffmpeg", "libswresample.a": "ffmpeg", "libswscale.a": "ffmpeg",
    "libjxl_cms.a": "libjxl", "libjxl_threads.a": "libjxl", "libopencore-amrnb.a": "libopencoreamr",
    "libopencore-amrwb.a": "libopencoreamr", "libvorbisenc.a": "libvorbis", "libvorbisfile.a": "libvorbis",
    "libmp3lame.a": "libmp3lame", "libcrypto.a": "openssl", "libssl.a": "openssl",
    "libSvtAv1Enc.a": "libsvtav1", "librav1e.a": "librav1e",
    "libfdk-aac.a": "libfdk-aac", "liblcms2.a": "lcms2", "libfontconfig.a": "fontconfig",
    "librsvg-2.a": "librsvg",
    "libcairo.a": "cairo", "libcairo-gobject.a": "cairo",
    "libpango-1.0.a": "pango", "libpangoft2-1.0.a": "pango", "libpangocairo-1.0.a": "pango",
    "libglib-2.0.a": "glib", "libgobject-2.0.a": "glib", "libgio-2.0.a": "glib",
    "libgmodule-2.0.a": "glib", "libgthread-2.0.a": "glib",
    "libzimg.a": "libzimg", "libfftw3.a": "fftw", "libfftw3f.a": "fftw",
}


def package_origins(database):
    found = {}
    for block in database.strip().split("\n\n"):
        fields = {line[0]: line[2:] for line in block.splitlines() if line[1:2] == ":"}
        if "P" not in fields:
            continue
        name, ver, origin = (fields.get(k) for k in ("P", "V", "o"))
        if not all(isinstance(v, str) and NAME.fullmatch(v) for v in (name, ver, origin)):
            raise ValueError("Invalid installed APK identity")
        owner = f"{name}-{ver}"
        if owner in found:
            raise ValueError("Duplicate installed APK identity")
        found[owner] = name, ver, origin
    if not found:
        raise ValueError("Empty installed APK inventory")
    return found


def normalized(archive, packages, versions):
    archive_name = archive["name"]
    expected_origin = EXPECTED_ALPINE_ORIGINS.get(archive_name)
    if archive.get("apkOwner") is not None:
        ident = packages.get(archive["apkOwner"])
        if not ident:
            raise ValueError("Linker APK owner is absent from the installed package records")
        name, version, source_package = ident
        if expected_origin is not None and expected_origin != source_package:
            raise ValueError("Static archive has the wrong Alpine source origin")
        return {
            "name": source_package, "version": version, "apk": name,
            "purl": f"pkg:apk/alpine/{source_package}@{version}?arch=x86_64&distro=alpine-3.24",
        }
    if archive_name == "libfreetype.a":
        fixed = "f3ca71c9900fe860849b3163a6e2c1e765b291d9"
        release = versions.get("libfreetype")
        if (release == "2.14.3" and versions.get("freetype_patch") == fixed
                and versions.get("freetype_archive_sha256") == archive["sha256"]):
            return {"name": "freetype", "version": release, "sourcePatch": fixed,
                    "purl": f"pkg:generic/freetype@{release}"}
    if expected_origin is not None:
        return None  # Never substitute unbound metadata for a matched archive.
    if archive_name == "libintl.a":
        revision = "33934de09af6a6627eb44e310a8079df009abdbb"
        if versions.get("glib") == "2.84.1" and versions.get("glib_proxy_libintl") == revision:
            return {"name": "proxy-libintl", "version": revision, "sourceRevision": revision,
                    "purl": f"pkg:generic/proxy-libintl@{revision}"}
        return None
    if archive_name in VENDORED:
        name, ver, revision = VENDORED[archive_name]
        if versions.get("libjxl") != "0.11.2":
            raise ValueError("Unreviewed JPEG XL vendor dependency pin")
        return {
            "name": name, "version": ver, "sourceRevision": revision,
            "purl": f"pkg:generic/{name}@{ver}",
        }
    key = SOURCE_ALIASES.get(archive_name, archive_name.removesuffix(".a"))
    value = versions.get(key)
    if isinstance(value, str) and NAME.fullmatch(value):
        return {"name": key, "version": value, "purl": f"pkg:generic/{key}@{value}"}
    return None


def reconcile(versions, packages, receipts, binary_hashes):
    labels = {"ffmpeg", "ffprobe"}
    if set(receipts) != labels or set(binary_hashes) != labels:
        raise ValueError("Both exact executable receipts are required")
    if any(not re.fullmatch(SHA, s) for s in binary_hashes.values()):
        raise ValueError("Invalid expected executable digest")
    accounted, unresolved = [], []
    for label, receipt in sorted(receipts.items()):
        if receipt["binarySha256"] != binary_hashes[label]:
            raise ValueError("Archive receipt does not match the shipped binary")
        if not receipt["archives"]:
            raise ValueError("Empty archive receipt")
        seen = set()
        for archive in receipt["archives"]:
            name, h = archive["name"], archive["sha256"]
            if not NAME.fullmatch(name) or not SHA.fullmatch(h) or (name, h) in seen:
                raise ValueError("Invalid archive receipt")
            if type(archive["members"]) is not int or archive["members"] < 1:
                raise ValueError("Empty archive contribution")
            seen.add((name, h))
            if "expat" in name.lower():
                raise ValueError("Expat archive was linked into a final executable")
            row = {"binary": label, "archive": name, "archiveSha256": h, "members": archive["members"]}
            ident = normalized(archive, packages, versions)
            if ident is None:
                unresolved.append(row)
            else:
                accounted.append(row | ident)
    if not any(item["name"] == "ffmpeg" and item["binary"] == "ffmpeg" for item in accounted):
        raise ValueError("Missing core FFmpeg source identity")
    # Report uncertainty explicitly. A later gate must consider anything unresolved,
    # never dispose of it or call this an inventory pass from the counts alone.
    return {"schemaVersion": 1, "linked": accounted, "unresolved": unresolved,
            "coverageComplete": not unresolved}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--versions", required=True, type=Path)
    parser.add_argument("--apk-db", required=True, type=Path)
    for label in ("ffmpeg", "ffprobe"):
        parser.add_argument(f"--{label}", required=True, type=Path)
        parser.add_argument(f"--{label}-receipt", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    a = parser.parse_args()
    labels = ("ffmpeg", "ffprobe")
    evidence = reconcile(json.loads(a.versions.read_text()), package_origins(a.apk_db.read_text()),
                         {label: json.loads(getattr(a, f"{label}_receipt").read_text()) for label in labels},
                         {label: digest(getattr(a, label)) for label in labels})
    with a.output.open("x") as out:
        out.write(json.dumps(evidence, indent=2, sort_keys=True) + "\n")
    return 0 if evidence["coverageComplete"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
