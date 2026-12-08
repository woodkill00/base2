"""Stream an allowlisted stage journal; never expose commands or raw output."""
import argparse
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time

from project_build_log import COMPONENTS

PHASES = {
    "build": ("verify-ffmpeg-source", "verify-openssl-source", "prepare-recipe",
              "container-build", "record-local-binaries"),
    "runtime": ("verify-recipe-inputs", "check-ffmpeg-binary", "check-ffprobe-binary",
                "decode-media", "encode-media", "https-loopback", "srt-loopback",
                "jpeg-xl-roundtrip", "render-svg-text", "write-parity-receipt"),
}
HOST = re.compile(rb"BASE2_PROGRESS ([a-z-]{1,32}) (started|completed)")
STEP = re.compile(rb"#([1-9][0-9]{0,2}) (.+)")
LAYER = re.compile(rb"\[(builder|parity-export|final1|final2) ([1-9][0-9]{0,2})/([1-9][0-9]{0,2})\] (RUN|COPY|WORKDIR|FROM) (.*)")
INTERNAL = {
    b"[internal] load build definition from Dockerfile": "load-recipe",
    b"[internal] load .dockerignore": "load-ignore",
    b"[internal] load build context": "load-context",
    b"exporting to client directory": "export-local",
}
TERMINAL = re.compile(rb"(DONE)(?: [0-9.]+s)?|(CACHED)|((?:ERROR|CANCELED)(?:: .*)?)")
CONFIGURED = re.compile(rb"[0-9.]+ BASE2_FFMPEG_CONFIGURE_OK")
EXTRA = {**COMPONENTS, "openssl": (b"/base2-openssl-source",),
         "alpine-packages": (b"apk add ",), "xvid": (b"xvidcore", b"XVID_URL"),
         "librsvg": (b"librsvg.tar.xz",), "aom": (b"AOM_COMMIT", b"cd aom"),
         "svt-av1": (b"SVT_AV1_URL",), "ffmpeg-source": (b"COPY verified/ffmpeg-",)}


class Progress:
    def __init__(self, mode, run, source, attempt, clock=time.monotonic):
        self.mode, self.run, self.source, self.attempt = mode, run, source, attempt
        self.clock = clock
        self.start = clock()
        self.stages = {}
        self.truncated = False

    def record(self, key, data, status):
        prior = self.stages.get(key)
        if prior:
            if prior["status"] != "started" or (status == "started" and not data):
                return None
            if status == "started" and "position" in prior:
                return None
            row = {**prior, **data}
        else:
            if len(self.stages) >= 256:
                self.truncated = True
                return None
            row = {**data, "startedSeconds": self.elapsed()}
        row.update(stage=key, status=status, updatedSeconds=self.elapsed())
        self.stages[key] = row
        return row

    def elapsed(self):
        return int(self.clock() - self.start)

    def event(self, line):
        if note := HOST.fullmatch(line):
            name = note[1].decode()
            if name in PHASES[self.mode]:
                return self.record(name, {"kind": "phase"}, note[2].decode())
        if self.mode != "build" or not (event := STEP.fullmatch(line)):
            return None
        key = "buildkit-" + event[1].decode()
        body = event[2]
        if header := LAYER.fullmatch(body):
            stage, position, total, operation, detail = header.groups()
            if int(position) > int(total):
                return None
            return self.record(key, {
                "kind": "layer", "target": stage.decode(), "position": int(position),
                "total": int(total), "operation": operation.decode(),
                "components": sorted(name for name, needles in EXTRA.items()
                                     if any(needle in detail for needle in needles)),
            }, "started")
        if body in INTERNAL:
            return self.record(key, {"kind": "internal", "component": INTERNAL[body]}, "started")
        if key not in self.stages:
            return None
        if CONFIGURED.fullmatch(body) and "ffmpeg" in self.stages[key].get("components", []):
            return self.record("ffmpeg-configure", {"kind": "phase", "vertex": key}, "completed")
        if result := TERMINAL.fullmatch(body):
            status = "completed" if result[1] else "cached" if result[2] else (
                "failed" if result[3].startswith(b"ERROR") else "canceled")
            return self.record(key, {}, status)
        return None

    def receipt(self):
        return {"schemaVersion": 1, "mode": self.mode, "run": self.run,
                "sourceCommit": self.source, "attempt": self.attempt,
                "elapsedSeconds": self.elapsed(), "truncated": self.truncated,
                "stages": list(self.stages.values())}

    def save(self, path):
        with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as file:
            temporary = Path(file.name)
            try:
                json.dump(self.receipt(), file, sort_keys=True)
                file.write("\n")
                file.flush()
                os.replace(temporary, path)
            finally:
                temporary.unlink(missing_ok=True)


def lines(stream, limit=65536):
    while chunk := stream.readline(limit + 1):
        if len(chunk) > limit:
            while not chunk.endswith(b"\n") and (chunk := stream.readline(limit + 1)):
                pass
            continue
        if chunk.endswith(b"\n"):
            yield chunk.rstrip(b"\r\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=PHASES)
    parser.add_argument("path", type=Path)
    parser.add_argument("--head", required=True)
    parser.add_argument("--run", type=int, required=True)
    parser.add_argument("--attempt", type=int, required=True)
    args = parser.parse_args()
    if (not re.fullmatch("[a-f0-9]{40}", args.head)
            or not 0 < args.run < 10**20 or not 0 < args.attempt < 1000):
        parser.error("invalid build identity")
    progress = Progress(args.mode, args.run, args.head, args.attempt)
    progress.save(args.path)
    for line in lines(sys.stdin.buffer):
        if observed := progress.event(line):
            progress.save(args.path)
            print(json.dumps({"base2Stage": observed}, sort_keys=True), flush=True)
    progress.save(args.path)


if __name__ == "__main__":
    main()
