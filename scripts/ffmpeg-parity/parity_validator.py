#!/usr/bin/env python3
"""Host-side parity smoke for source-authenticated FFmpeg outputs. No uploads."""
import argparse
import functools
import hashlib
import http.server
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import socket
import ssl
import subprocess
import tempfile
import threading
import time

from encoder_diagnostics import Trace, EncoderFailure
from svg_text_fixture import svg_text_smoke

RECIPE_SHA256 = "0943114cc3b3e2d44d0c1ec8e6d8bfd86dc5dfb8243e6a087c105284be9ea0a7"
FONTCONFIG_LIBXML2_RECIPE_SHA = "9b1cecbb806b505067733c767ceecf8107b16500fec115a50a8e40dd727db59f"
FONTCONFIG_LINK_VERIFIED_RECIPE_SHA = "d7edadc00d583a633495c3591e5659c4abc5d61303b19454c63dc2f898c150c8"
FFMPEG_91_RECIPE_SHA = "54dd164c0c41e3ab5fee306d48ee398433b421be9ce543908f4de8a2c72bdfbb"
from ffmpeg_91_backport_variant import PATCHED as FFMPEG_91_BACKPORT_RECIPE_SHA, RECEIPT as FFMPEG_91_BACKPORT_RECEIPT_SHA

FFMPEG_91_RECIPES = {FFMPEG_91_RECIPE_SHA, FFMPEG_91_BACKPORT_RECIPE_SHA}
LINK_VERIFIED_RECIPES = {FONTCONFIG_LINK_VERIFIED_RECIPE_SHA} | FFMPEG_91_RECIPES
FONTCONFIG_RECIPES = {FONTCONFIG_LIBXML2_RECIPE_SHA} | LINK_VERIFIED_RECIPES
ACCEPTED_RECIPES = {RECIPE_SHA256} | FONTCONFIG_RECIPES
OPENSSL_VERSION = "OpenSSL 3.5.10 1 Dec 2026"
REQUIRED_PROTOCOLS = {"srt", "sftp", "rtmp", "amqp", "https"}
FEATURE = re.compile(r"--(?:enable|disable)-[a-zA-Z0-9_-]+")
ENV = {k: v for k, v in os.environ.items() if k.lower() not in {
    "http_proxy", "https_proxy", "all_proxy", "no_proxy", "ld_preload", "ld_library_path",
    "ld_audit", "ffreport", "openssl_conf", "openssl_modules",
}}
ENV.update(LC_ALL="C", LANG="C", AV_LOG_FORCE_NOCOLOR="1")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def command(argv, stage, seconds=20):
    # Stage labels, never argv/stderr: loopback SRT contains a disposable password.
    try:
        result = subprocess.run(argv, capture_output=True, timeout=seconds, env=ENV)
    except (OSError, subprocess.TimeoutExpired):
        raise ValueError(stage + ": command unavailable or timed out") from None
    require(result.returncode == 0, stage + ": command failed")
    return result.stdout.decode("utf-8", "replace")


def jpeg_xl_smoke(ffmpeg, ffprobe, target):
    width, height = 32, 24
    rgb = bytes((x * 11 + y * 7 + c * 73) % 256
                for y in range(height) for x in range(width) for c in range(3))
    sample, encoded, decoded = (target / name for name in ("fixture.rgb", "fixture.jxl", "decoded.rgb"))
    sample.write_bytes(rgb)
    command([ffmpeg, "-nostdin", "-v", "error", "-xerror", "-f", "rawvideo",
             "-pixel_format", "rgb24", "-video_size", f"{width}x{height}", "-i", sample,
             "-frames:v", "1", "-c:v", "libjxl", "-distance", "0", "-effort", "1",
             "-threads", "1", "-f", "image2", "-update", "1", encoded],
            "jpeg-xl lossless encode")
    streams = json.loads(command(
        [ffprobe, "-v", "error", "-show_entries", "stream=codec_name,width,height",
         "-of", "json", encoded], "jpeg-xl stream metadata"))["streams"]
    require(streams == [{"codec_name": "jpegxl", "width": width, "height": height}],
            "jpeg-xl stream codec or dimensions changed")
    command([ffmpeg, "-nostdin", "-v", "error", "-xerror", "-threads", "1", "-i", encoded,
             "-frames:v", "1", "-c:v", "rawvideo", "-threads", "1", "-pix_fmt", "rgb24",
             "-f", "rawvideo", decoded], "jpeg-xl lossless decode")
    require(decoded.stat().st_size == len(rgb) and decoded.read_bytes() == rgb,
            "jpeg-xl lossless round trip changed RGB pixels")
    return {"codec": "jpegxl", "width": width, "height": height, "rgbSha256": sha(sample)}


def sha(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def recipe_flags(content):
    version_marker = re.search(r"^ARG FFMPEG_VERSION=(?:9\.0\.3|9\.1)$", content, re.M)
    require(version_marker is not None, "missing pinned FFmpeg version marker")
    build_start = version_marker.start()
    query = content.index("  ./configure", build_start)
    end = content.index("  || (cat ffbuild/config.log", query)
    flags = set(FEATURE.findall(content[query:end]))
    require(sum(f.startswith("--enable-lib") for f in flags) == 52,
            "expected exactly 52 unique recipe external-library enables")
    require("--enable-libvpl" in flags and "--enable-openssl" in flags,
            "recipe lacks libvpl/OpenSSL")
    return flags


def validate_version(name, output, expected, version="9.0.3"):
    lines = output.splitlines()
    require(lines and re.match(rf"^{name} version {re.escape(version)}(?:\s|$)", lines[0]),
            name + ": unexpected version")
    configs = [line.split(":", 1)[1] for line in lines if line.startswith("configuration:")]
    require(len(configs) == 1, name + ": expected one embedded configuration")
    flags = {arg for arg in shlex.split(configs[0]) if FEATURE.fullmatch(arg)}
    missing = sorted(expected - flags)
    extra = sorted(f for f in flags - expected if f.startswith("--enable-lib"))
    require(not missing and not extra,
            name + ": configure mismatch; missing=" + ",".join(missing) + "; extra=" + ",".join(extra))


def validate_elf(header, segments, dynamic):
    require(re.search(r"Class:\s+ELF64", header) and "Advanced Micro Devices X86-64" in header,
            "ELF must be x86-64")
    require(re.search(r"Type:\s+DYN\b", header), "ELF must be PIE")
    require(not re.search(r"^\s*INTERP\s", segments, re.M), "unexpected ELF interpreter")
    require(not re.search(r"\((?:NEEDED|RPATH|RUNPATH)\)", dynamic), "not statically linked")
    require(re.search(r"^\s*GNU_RELRO\s", segments, re.M), "missing RELRO")
    require(re.search(r"\(BIND_NOW\)|\((?:FLAGS|FLAGS_1)\).*\b(?:NOW|BIND_NOW)\b", dynamic), "missing NOW")
    stacks = [line.split() for line in segments.splitlines() if line.split()[:1] == ["GNU_STACK"]]
    require(len(stacks) == 1 and len(stacks[0]) >= 8 and int(stacks[0][5], 16) == 2 * 1024 * 1024
            and "".join(stacks[0][6:-1]) == "RW", "stack must be 2 MiB, non-executable")


def validate_binary(path, flags, version):
    label = path.name
    validate_version(label, command([path, "-version"], label + "-version"), flags, version)
    validate_elf(*(command(["readelf", "-W", flag, path], label + "-ELF")
                   for flag in ("-h", "-l", "-d")))
    banner = command(["strings", path], label + "-OpenSSL", 40)
    openssl = {s for s in banner.splitlines() if re.match(r"^OpenSSL [0-9]+\.[0-9]+\.[0-9]+", s)}
    require(openssl == {OPENSSL_VERSION}, label + ": wrong or duplicate embedded OpenSSL version")
    protocols = command([path, "-protocols"], label + "-protocols")
    _, marker, directions = protocols.partition("Input:")
    incoming, secondary, outgoing = directions.partition("Output:")
    require(marker and secondary and all(REQUIRED_PROTOCOLS <= set(block.split())
                                         for block in (incoming, outgoing)),
            label + ": required input or output protocols missing")
    return {"sha256": sha(path), "openssl": OPENSSL_VERSION}


def probe(ffprobe, path, wanted):
    data = command([ffprobe, "-v", "error", "-show_entries", "stream=codec_name",
                    "-of", "default=noprint_wrappers=1:nokey=1", path], "probe-" + path.name)
    require(data.strip() == wanted, path.name + ": wrong codec")


def local_media(ffmpeg, ffprobe, stock, target):
    common = [stock, "-v", "error", "-nostdin", "-y", "-filter_threads", "1"]
    tone = ["-f", "lavfi", "-i", "sine=frequency=440:duration=0.25"]
    clip = ["-f", "lavfi", "-i", "color=c=blue:s=64x64:r=4:d=1"]
    choices = [
        ("tone.mp3", "mp3", tone + ["-c:a", "libmp3lame"]),
        ("tone.ogg", "vorbis", tone + ["-c:a", "libvorbis"]),
        ("clip.mp4", "h264", clip + ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-movflags", "empty_moov+frag_keyframe"]),
        ("clip.webm", "vp8", clip + ["-c:v", "libvpx", "-pix_fmt", "yuv420p"]),
    ]
    for name, codec, options in choices:
        path = target / name
        command(common + options + ["-threads", "1", path], "generate-" + name)
        probe(ffprobe, path, codec)
        command([ffmpeg, "-v", "error", "-nostdin", "-xerror", "-i", path, "-f", "null", "-"],
                "decode-" + name)
    source = target / "tile.svg"
    raw = target / "tile.bgra"
    source.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32">'
                      '<rect width="32" height="32" fill="blue"/></svg>', encoding="utf-8")
    command([ffmpeg, "-nostdin", "-v", "error", "-xerror", "-f", "image2", "-c:v", "librsvg",
             "-i", source, "-frames:v", "1", "-pix_fmt", "bgra", "-f", "rawvideo", "-y", raw],
            "decode-svg")
    require(raw.is_file() and raw.stat().st_size == 4096
            and raw.read_bytes() == bytes((255, 0, 0, 255)) * 1024,
            "decode-svg: expected one 32x32 opaque blue frame")
    return [item[1] for item in choices] + ["svg"]


def encoder_output(ffmpeg, stock, target, trace):
    """Exercise the repaired codec wrappers with finite, generated media."""
    stock_probe = stock.with_name("ffprobe")
    common = ["-nostdin", "-v", "error", "-y", "-filter_threads", "1"]
    fixtures = [
        ("shine.mp3", ["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=0.35",
                       "-ac", "1", "-c:a", "libshine", "-b:a", "64k"],
         {"codec_name": "mp3", "sample_rate": "44100", "channels": 1}, None),
        ("rav1e.ivf", ["-f", "lavfi", "-i", "testsrc2=size=64x64:rate=4", "-frames:v", "4",
                        "-pix_fmt", "yuv420p", "-threads", "2", "-c:v", "librav1e", "-speed", "10",
                        "-f", "ivf"],
         {"codec_name": "av1", "width": 64, "height": 64, "pix_fmt": "yuv420p"}, 4),
    ]

    trace.env = ENV
    proof = {}
    failed = False
    for filename, options, expected, frames in fixtures:
        fixture = "FIXTURE/" + filename
        labels = [filename + "-" + suffix for suffix in (
            "candidate-encode", "independent-probe", "verify-parameters", "independent-decode")]
        commands = [
            (("candidate-ffmpeg", ffmpeg), common + options + [fixture]),
            (("system-ffprobe", stock_probe), ["-v", "error", "-count_frames", "-show_entries",
                "stream=codec_name,sample_rate,channels,width,height,pix_fmt,nb_read_frames",
                "-of", "json", fixture]),
            None,
            (("system-ffmpeg", stock), ["-nostdin", "-v", "error", "-xerror", "-i", fixture,
                                        "-f", "null", "-"]),
        ]
        for index, (label, command_spec) in enumerate(zip(labels, commands, strict=True)):
            try:
                if index == 2:
                    actual_count = None
                    row = trace.begin(label, expected=expected,
                                      expectedFrames=frames, minimumFrames=2 if frames is None else frames)
                    try:
                        streams = json.loads(report).get("streams", [])
                        if not isinstance(streams, list) or len(streams) != 1:
                            trace.failure(row, "wrong_stream_count", b"", None,
                                          observedStreamCount=len(streams) if isinstance(streams, list) else None)
                        info = streams[0]
                        mismatches = [key for key, val in expected.items() if info.get(key) != val]
                        if mismatches:
                            observed = {}
                            for key in mismatches:
                                value = info.get(key)
                                if (key in {"channels", "width", "height"} and type(value) is int
                                        and 0 <= value <= 65536):
                                    observed[key] = value
                                elif (key == "sample_rate" and isinstance(value, str)
                                      and re.fullmatch("[0-9]{1,6}", value)):
                                    observed[key] = value
                                elif key == "codec_name" and value in ("mp3", "av1", "aac", "mp2"):
                                    observed[key] = value
                                elif key == "pix_fmt" and value in ("yuv420p", "yuv420p10le", "yuv444p"):
                                    observed[key] = value
                            trace.failure(row, "wrong_media_parameters", b"", None,
                                          mismatchedFields=mismatches, observed=observed)
                        n = info.get("nb_read_frames", "")
                        if isinstance(n, str) and re.fullmatch("[0-9]{1,8}", n):
                            actual_count = int(n)
                        if actual_count is None:
                            trace.failure(row, "invalid_frame_count", b"", None)
                        if not (actual_count == frames if frames is not None else actual_count >= 2):
                            trace.failure(row, "wrong_frame_count", b"", None,
                                          observedFrames=actual_count)
                    except (ValueError, UnicodeError, AttributeError, TypeError):
                        trace.failure(row, "invalid_probe_json", b"", None)
                    trace.end(row, "passed", observedFrames=actual_count)
                else:
                    role_and_bin, tokens = command_spec
                    result = trace.run(label, role_and_bin, tokens, target, filename)
                    if index == 1:
                        report = result
            except EncoderFailure:
                failed = True
                for pending in labels[index + 1:]:
                    trace.block(pending, label)
                break
        else:
            proof[filename] = {**expected, "decodedFrames": actual_count, "decodeDiagnostics": "none"}
    if failed:
        raise EncoderFailure("one or more encoder fixtures failed")
    return proof


def font_smoke(ffmpeg, target):
    subtitle = target / "font-fixture.ass"
    subtitle.write_text("""[Script Info]
ScriptType: v4.00+
PlayResX: 320
PlayResY: 180
[V4+ Styles]
Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding
Style: Default,DejaVu Sans,30,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,2,15,15,14,1
[Events]
Format: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text
Dialogue: 0,0:00:00.00,0:00:00.20,Default,,0,0,0,,Base2 Subtitle
""")
    rendered, reference = (target / name for name in ("font-gray.bin", "baseline-gray.bin"))
    for output, filter_chain in (
        (rendered, f"subtitles={subtitle}:fontsdir=/usr/share/fonts/truetype/dejavu,format=gray"),
        (reference, "format=gray"),
    ):
        command([ffmpeg, "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                 "color=c=black:size=320x180:rate=10", "-vf", filter_chain, "-frames:v", "1",
                 "-c:v", "rawvideo", "-f", "rawvideo", output], "subtitle render", seconds=25)
    pixels, baseline = rendered.read_bytes(), reference.read_bytes()
    require(len(pixels) == len(baseline) == 320 * 180, "unexpected subtitle frame size")
    changed = sum(left != right for left, right in zip(pixels, baseline, strict=True))
    require(100 < changed < 10000, "subtitle was missing or drew outside fixture bounds")
    return {"pixelsChanged": changed, "frameSha256": sha(rendered)}


def https_smoke(ffprobe, target):
    cert, key = target / "certificate.pem", target / "key.pem"
    command(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt",
             "ec_paramgen_curve:prime256v1", "-days", "2", "-noenc", "-subj", "/CN=127.0.0.1",
             "-addext", "subjectAltName=IP:127.0.0.1", "-keyout", key, "-out", cert], "test-CA")

    class Handler(http.server.SimpleHTTPRequestHandler):
        def do_GET(self):
            if self.path != "/tone.mp3":
                self.send_error(404)
                return
            super().do_GET()

        def log_message(self, *_args):
            pass

    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(cert, key)
    with http.server.ThreadingHTTPServer(("127.0.0.1", 0),
                                         functools.partial(Handler, directory=str(target))) as server:
        server.socket = context.wrap_socket(server.socket, server_side=True)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            actual = command([ffprobe, "-v", "error", "-tls_verify", "1", "-ca_file", cert,
                              "-show_entries", "stream=codec_name", "-of",
                              "default=noprint_wrappers=1:nokey=1",
                              f"https://127.0.0.1:{server.server_port}/tone.mp3"], "verified-loopback-HTTPS")
            require(actual.strip() == "mp3", "wrong HTTPS fixture codec")
        finally:
            server.shutdown()
            thread.join(timeout=5)


def srt_smoke(ffmpeg, ffprobe):
    # A one-shot loopback-only transport. Never print commands, args or raw errors.
    phrase = secrets.token_hex(18)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    base = f"srt://127.0.0.1:{port}?passphrase={phrase}&pbkeylen=16&transtype=live&linger=2"
    receiver_args = [ffprobe, "-v", "error", "-f", "mpegts", "-select_streams", "v:0", "-count_frames",
                     "-show_entries", "stream=nb_read_frames", "-of", "json", base + "&mode=listener"]
    # An additional second of synthetic silence lets the entire video drain
    # from SRT's jitter buffer. No early reader close or header-only success.
    sender_args = [ffmpeg, "-v", "error", "-nostdin", "-re", "-f", "lavfi", "-i",
                   "color=c=blue:s=64x64:r=10:d=2", "-re", "-f", "lavfi", "-i",
                   "anullsrc=r=48000:cl=mono:d=3", "-map", "0:v", "-map", "1:a",
                   "-c:v", "mpeg2video", "-c:a", "mp2", "-threads", "1",
                   "-muxdelay", "0", "-flush_packets", "1", "-f", "mpegts",
                   base + "&mode=caller"]
    try:
        with subprocess.Popen(receiver_args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=ENV) as receiver:
            try:
                time.sleep(0.7)
                command(sender_args, "encrypted-loopback-SRT-sender", 15)
                raw, _ = receiver.communicate(timeout=15)
                require(receiver.returncode == 0, "encrypted-loopback-SRT receiver failed")
            finally:
                if receiver.poll() is None:
                    receiver.kill()
        counts = {int(stream["nb_read_frames"]) for stream in json.loads(raw)["streams"]}
        require(counts == {20}, "encrypted-loopback-SRT frame count mismatch")
    except (OSError, subprocess.TimeoutExpired, KeyError, ValueError):
        raise ValueError("encrypted-loopback-SRT did not confirm complete 20-frame transfer") from None


def self_test():
    header = "Class: ELF64\nType: DYN (PIE)\nMachine: Advanced Micro Devices X86-64"
    stacks = " GNU_RELRO 0x0 0x0 0x0 0x0 0x0 R 0x1\n GNU_STACK 0x0 0x0 0x0 0x0 0x200000 RW 0x10"
    dyn = "(FLAGS_1) Flags: NOW PIE"
    validate_elf(header, stacks, dyn)
    for changed in ((header, stacks + "\n INTERP foo", dyn),
                    (header, stacks.replace(" RW ", " RWE "), dyn),
                    (header, stacks, dyn + "\n (NEEDED) Shared library: [libcrypto.so.3]")):
        try:
            validate_elf(*changed)
        except ValueError:
            continue
        raise ValueError("ELF fixture incorrectly passed")
    synthetic = ["--enable-libvpl"] + [f"--enable-libexample{i}" for i in range(51)]
    synthetic += ["--enable-openssl", "--disable-shared"]
    recipe = "ARG FFMPEG_VERSION=9.0.3\n  ./configure " + " ".join(synthetic) + "\n  || (cat ffbuild/config.log"
    flags = recipe_flags(recipe)
    validate_version("ffmpeg", "ffmpeg version 9.0.3\nconfiguration: " + " ".join(synthetic), flags)
    try:
        validate_version("ffmpeg", "ffmpeg version 9.0.3\nconfiguration: --enable-openssl", flags)
    except ValueError:
        return
    raise ValueError("incomplete feature fixture incorrectly passed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bin-dir", type=Path)
    parser.add_argument("--recipe", type=Path)
    parser.add_argument("--fixture-ffmpeg", type=Path, default=Path("/usr/bin/ffmpeg"))
    parser.add_argument("--evidence", type=Path)
    parser.add_argument("--encoder-evidence", type=Path)
    parser.add_argument("--private-encoder-dir", type=Path)
    parser.add_argument("--encoder-only", type=Path)
    parser.add_argument("--stock-encoder-fixtures", action="store_true")
    parser.add_argument("--check-recipe-only", action="store_true")
    parser.add_argument("--require-exact-91-backport", action="store_true")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        self_test()
        print("Parity validator fixtures passed")
        return
    if args.require_exact_91_backport:
        require(args.recipe is not None and sha(args.recipe) == FFMPEG_91_BACKPORT_RECIPE_SHA,
                "required exact FFmpeg 9.1 backport recipe was not selected")
    if args.check_recipe_only:
        if not args.recipe:
            parser.error("--recipe is required")
        exact = sha(args.recipe)
        require(exact in ACCEPTED_RECIPES, "unverified parity recipe")
        recipe = args.recipe.read_text()
        if exact in LINK_VERIFIED_RECIPES:
            require(recipe.count("ARG LIBJXL_VERSION=0.11.2\n") == 1 and
                    recipe.count("libjxl: env.LIBJXL_VERSION") == 1,
                    "JPEG XL source identity is absent from the versions receipt")
        recipe_flags(recipe)
        return
    if args.private_encoder_dir:
        if os.getenv("GITHUB_ACTIONS") or os.getenv("CI"):
            parser.error("private encoder stderr is only available for local runs")
        args.private_encoder_dir.mkdir(mode=0o700)
    if args.encoder_evidence and args.encoder_evidence.exists():
        parser.error("encoder evidence destination already exists")
    if args.stock_encoder_fixtures or args.encoder_only:
        if not args.encoder_evidence:
            parser.error("--encoder-evidence is required")
        stock = args.fixture_ffmpeg.resolve()
        encoder = args.encoder_only.resolve() if args.encoder_only else stock
        with tempfile.TemporaryDirectory(prefix="base2-encoder-replay-") as target:
            encoder_output(encoder, stock, Path(target), Trace(args.encoder_evidence, args.private_encoder_dir))
        return
    if not all((args.bin_dir, args.recipe, args.evidence)):
        parser.error("--bin-dir, --recipe, and --evidence are required")
    def progress(name, status):
        print(f"BASE2_PROGRESS {name} {status}", flush=True)

    progress("verify-recipe-inputs", "started")
    require(not args.evidence.exists(), "evidence destination already exists")
    exact_recipe = sha(args.recipe)
    require(exact_recipe in ACCEPTED_RECIPES, "unverified parity recipe")
    version = "9.1" if exact_recipe in FFMPEG_91_RECIPES else "9.0.3"
    source_receipt = args.bin_dir / "ffmpeg-source-provenance.json"
    if exact_recipe == FFMPEG_91_BACKPORT_RECIPE_SHA:
        require(source_receipt.is_file() and not source_receipt.is_symlink()
                and source_receipt.stat().st_size <= 1024
                and sha(source_receipt) == FFMPEG_91_BACKPORT_RECEIPT_SHA,
                "missing or invalid exact backport source receipt")
    else:
        require(not source_receipt.exists() and not source_receipt.is_symlink(),
                "unexpected source backport receipt for stock recipe")
    flags = recipe_flags(args.recipe.read_text())
    ffmpeg, ffprobe = (args.bin_dir.resolve() / name for name in ("ffmpeg", "ffprobe"))
    require(all(path.is_file() and not path.is_symlink() for path in (ffmpeg, ffprobe)),
            "candidate outputs must be regular, non-symlink files")
    stock = args.fixture_ffmpeg.resolve()
    require(stock not in {ffmpeg, ffprobe}, "fixture encoder must be independent of candidate")
    versions = args.bin_dir / "versions.json"
    require(versions.is_file() and not versions.is_symlink() and versions.stat().st_size <= 32768,
            "expected bounded builder version receipt")
    declared = json.loads(versions.read_text())
    require(declared.get("ffmpeg") == version and declared.get("openssl") == "3.5.10"
            and declared.get("librsvg") == "2.62.2",
            "builder version receipt differs")

    if exact_recipe in FONTCONFIG_RECIPES:
        proof = args.bin_dir / "ffmpeg-static-xml.json"
        require(proof.is_file() and not proof.is_symlink() and proof.stat().st_size <= 1024,
                "missing bounded static XML receipt")
        require(json.loads(proof.read_text()) == {"backend": "libxml2",
                "ffmpegNoExpatSymbols": True, "ffprobeNoExpatSymbols": True},
                "static XML receipt failed")
        require(declared.get("fontconfig_xml_backend") == "libxml2"
                and declared.get("fontconfig") == "2.17.1" and "expat" not in declared,
                "unexpected Fontconfig backend in builder version receipt")
    progress("verify-recipe-inputs", "completed")
    binaries = {}
    for binary in (ffmpeg, ffprobe):
        phase = "check-" + binary.name + "-binary"
        progress(phase, "started")
        binaries[binary.name] = validate_binary(binary, flags, version)
        progress(phase, "completed")
    evidence = {"schemaVersion": 1, "recipeSha256": exact_recipe,
                "builderVersionsSha256": sha(versions),
                "externalSwitches": sorted(f for f in flags if f.startswith("--enable-lib")),
                "binaries": binaries}
    if exact_recipe == FFMPEG_91_BACKPORT_RECIPE_SHA:
        evidence["sourceBackportReceiptSha256"] = FFMPEG_91_BACKPORT_RECEIPT_SHA
    errors = []
    encoder_trace = Trace(args.encoder_evidence, args.private_encoder_dir)
    with tempfile.TemporaryDirectory(prefix="base2-parity-") as scratch:
        for phase, key, test, arguments in (
            ("decode-media", "mediaCodecs", local_media, (ffmpeg, ffprobe, stock, Path(scratch))),
            ("encode-media", "encoderOutputs", encoder_output, (ffmpeg, stock, Path(scratch), encoder_trace)),
            ("https-loopback", None, https_smoke, (ffprobe, Path(scratch))),
            ("srt-loopback", None, srt_smoke, (ffmpeg, ffprobe)),
        ):
            progress(phase, "started")
            try:
                result = test(*arguments)
            except (ValueError, EncoderFailure):
                errors.append(phase)
                continue
            if key:
                evidence[key] = result
            progress(phase, "completed")
    if exact_recipe in FONTCONFIG_RECIPES:
        with tempfile.TemporaryDirectory(prefix="base2-font-") as font_workspace:
            evidence["fontSubtitle"] = font_smoke(ffmpeg, Path(font_workspace))
        evidence["staticXmlReceiptSha256"] = sha(proof)
    if exact_recipe in LINK_VERIFIED_RECIPES:
        progress("jpeg-xl-roundtrip", "started")
        with tempfile.TemporaryDirectory(prefix="base2-jpeg-xl-") as jpeg_xl_workspace:
            evidence["jpegXl"] = jpeg_xl_smoke(ffmpeg, ffprobe, Path(jpeg_xl_workspace))
        progress("jpeg-xl-roundtrip", "completed")
        progress("render-svg-text", "started")
        evidence["svgText"] = {"redPixels": svg_text_smoke(
            ffmpeg, Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"))}
        progress("render-svg-text", "completed")
        origins = args.bin_dir / "linked-origins.json"
        require(origins.is_file() and not origins.is_symlink() and origins.stat().st_size <= 262144,
                "missing bounded static-origin receipt")
        ledger = json.loads(origins.read_text())
        require(ledger.get("schemaVersion") == 1 and isinstance(ledger.get("linked"), list),
                "invalid static-origin receipt")
        evidence["linkedOriginsSha256"] = sha(origins)
        for label, path in (("ffmpeg", ffmpeg), ("ffprobe", ffprobe)):
            receipt = args.bin_dir / f"{label}.link.json"
            require(receipt.is_file() and not receipt.is_symlink() and receipt.stat().st_size <= 262144,
                    "missing bounded binary link receipt")
            require(json.loads(receipt.read_text()).get("binarySha256") == sha(path),
                    f"{label} link receipt does not match its binary")
        evidence["linkReceiptsSha256"] = {
            label: sha(args.bin_dir / f"{label}.link.json") for label in ("ffmpeg", "ffprobe")}
    progress("write-parity-receipt", "started")
    if errors:
        raise ValueError("runtime checks failed: " + ", ".join(errors))
    evidence.update(loopbackHTTPS="ca_verified", loopbackSRT="aes128_20_frames")
    with args.evidence.open("x") as handle:
        json.dump(evidence, handle, indent=2, sort_keys=True)
        handle.write("\n")
    progress("write-parity-receipt", "completed")


if __name__ == "__main__":
    main()
