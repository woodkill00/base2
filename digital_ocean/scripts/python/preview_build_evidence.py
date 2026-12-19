"""Private PC-side typed transcript. Never serialize arbitrary remote text."""

import json
import os
import re
import selectors
import stat
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path

_SERVICES = set(
    [
        "react-app",
        "api",
        "api-migrate",
        "django",
        "nginx",
        "media-inspector-spool-init",
        "media-inspector",
        "nginx-static",
        "traefik",
        "celery-worker",
        "celery-content-worker",
        "celery-data-rights-worker",
        "celery-email-worker",
        "celery-beat",
        "flower",
    ]
)
# Persist only matched literals, never arbitrary surrounding messages.
_ERRORS = (
    "no space left on device",
    "out of memory",
    "cannot allocate memory",
    "temporary failure in name resolution",
    "no such host",
    "connection refused",
    "connection reset by peer",
    "i/o timeout",
    "context deadline exceeded",
    "tls handshake timeout",
    "certificate signed by unknown authority",
    "too many requests",
    "toomanyrequests",
    "pull access denied",
    "unauthorized",
    "failed to fetch anonymous token",
    "manifest unknown",
    "no match for platform",
    "no matching distribution found",
    "unable to locate package",
    "hash sum mismatch",
    "permission denied",
    "no such file or directory",
    "not found",
    "npm error code eresolve",
    "npm error code eusage",
    "failed to calculate checksum",
    "failed to compute cache key",
    "failed to resolve source metadata",
    "failed to solve",
    "did not complete successfully",
)
_LIMIT = 16 * 1024 * 1024


# Only identifiers reviewed in the media-inspector lock may cross this boundary.
_NATIVE_PACKAGES = frozenset(
    [
        "base-files",
        "gcc-14-base",
        "libbz2-1.0",
        "libbz2-dev",
        "libc6",
        "libc6-dev",
        "libcap-ng-dev",
        "libcap-ng0",
        "libffi-dev",
        "libffi8",
        "libgcc-s1",
        "libjpeg-turbo8",
        "libjpeg-turbo8-dev",
        "liblzma-dev",
        "liblzma5",
        "libssl-dev",
        "libssl3t64",
        "libstdc++6",
        "libzstd-dev",
        "libzstd1",
        "zlib1g",
        "zlib1g-dev",
    ]
)
_MISSING_PACKAGE = "Exact package missing from signed Ubuntu index"


_KNOWN_VERSIONS = frozenset(
    [
        "0.8.4-2build2",
        "1.0.8-5.1ubuntu0.1",
        "1.5.5+dfsg2-2build1.1",
        "1.5.5+dfsg2-2ubuntu0.1",
        "13ubuntu10.5",
        "14.2.0-4ubuntu2~24.04.1",
        "14.2.0-4ubuntu2~24.04.2",
        "1:1.3.dfsg-3.1ubuntu2.3",
        "2.1.5-2ubuntu2",
        "2.39-0ubuntu8.12",
        "2.39-0ubuntu8.13",
        "3.0.13-0ubuntu3.18",
        "3.4.6-1build1",
        "5.6.1+really5.4.5-1ubuntu0.4",
    ]
)


def _unknown_error(text):
    # Preserve an error class without retaining attacker-controlled messages.
    if re.search(r"(?i)authorization|token|secret|password|https?://|\bkey=|\benv\b", text):
        return None
    if re.search(r"(?i)\b(error|fatal|exception|failed|traceback|failure)\b", text):
        return "unclassified error (details omitted)"
    return None


def _package_error(line):
    mismatch = re.search(r"base2-package-mismatch:([a-z0-9+.-]+) version=([^ ]+)$", line)
    if mismatch and mismatch[1] in _NATIVE_PACKAGES:
        version = mismatch[2] if mismatch[2] in _KNOWN_VERSIONS else "unrecognized"
        return "signed package mismatch " + mismatch[1] + " version=" + version
    if "failed to calculate checksum" in line.lower() and "not found" in line.lower():
        return "checksum input not found"
    if _MISSING_PACKAGE not in line:
        return None
    package = line.partition(_MISSING_PACKAGE + ": ")[2]
    if package in _NATIVE_PACKAGES:
        return _MISSING_PACKAGE + ": " + package
    return _MISSING_PACKAGE


class _Attribution:
    """Resolve only after both streams drain. Parallel targets can fail independently."""

    def __init__(self):
        self.failed_stage = None
        self.target = None
        self.by_step = {}
        self.failed = {}
        self.by_stage = {}
        self.diagnostics = 0

    def observe(self, stage, fields, text):
        state = fields.get("state")
        if state == "failed":
            self.failed_stage = stage
        step = fields.get("step")
        service = fields.get("service")
        if service and re.search(r"\btarget [a-z0-9-]+: failed to solve", text):
            self.target = service
        if step is not None:
            if state in ("DONE", "CACHED", "CANCELED"):
                self.by_step.pop(step, None)
                self.failed.pop(step, None)
                return
            if state == "ERROR":
                self.failed[step] = service
        error = fields.get("error")
        if not error:
            return
        self.diagnostics += 1
        if error in (
            "failed to solve",
            "did not complete successfully",
            "stage failed",
            "process exited",
            "unclassified error (details omitted)",
        ):
            return
        if step is None:
            if stage != "compose-build":
                self.by_stage.setdefault(stage, error)
            return
        # Never use a successful sibling's error or a different step in the same target.
        if len(self.by_step) >= 1024 and step not in self.by_step:
            return
        is_pin = error.startswith(("signed package mismatch", "Exact package missing"))
        rank = 3 if is_pin else 2 if state == "ERROR" else 1
        if rank > self.by_step.get(step, (0,))[0]:
            self.by_step[step] = (rank, error, service)

    def resolve(self, status, last_stage, steps):
        if status == "completed":
            return None, None
        stage = self.failed_stage or last_stage
        if stage != "compose-build":
            return stage + " " + self.by_stage.get(stage, "no correlated cause captured"), None
        candidates = [k for k in self.failed if not self.target or steps.get(k) == self.target]
        if not self.failed:
            candidates = [
                k
                for k, (rank, _, _) in self.by_step.items()
                if rank == 3 and (not self.target or steps.get(k) == self.target)
            ]
        step = candidates[0] if len(candidates) == 1 else None
        service = self.target or steps.get(step)
        rank, cause, source = self.by_step.get(step, (0, None, None))
        if source != service or rank < 2:
            cause = None
        label = " ".join(
            v for v in (stage, service, "#" + str(step) if step is not None else None) if v
        )
        return label + " " + (cause or "no correlated cause captured"), service


class Evidence:
    def __init__(self, source, digest, stages, plan_digest):
        self.stages = stages
        self.attribution = _Attribution()
        self.start = time.monotonic()
        self.fd = None
        self.failure = False
        self.truncated = False
        self.size = self.rows = self.hidden = 0
        self.pending = {"stdout": b"", "stderr": b""}
        self.steps = {}
        self.first = None
        self.service = None
        self.stage = "preparation"
        self.status = "incomplete"
        self.markers = []
        self.build_id = None
        self.path = None
        try:
            self.trial = "trial-" + plan_digest[:16]
            self.build_id = digest[:16] if re.fullmatch("[a-f0-9]{64}", digest) else None
            if not (
                re.fullmatch(r"trial-[a-f0-9]{16}", self.trial)
                and re.fullmatch("[a-f0-9]{40}", source)
                and re.fullmatch("[a-f0-9]{64}", digest)
            ):
                raise ValueError()
            root = Path.home() / ".base2-preview-evidence"
            for directory in (root, root / self.trial):
                directory.mkdir(mode=0o700, exist_ok=True)
                st = directory.lstat()
                if (
                    directory.resolve() != directory
                    or not stat.S_ISDIR(st.st_mode)
                    or st.st_uid != os.geteuid()
                    or st.st_mode & 0o077
                ):
                    raise ValueError()
            self.path = directory / (digest[:16] + "-" + str(time.time_ns()) + ".jsonl")
            self.fd = os.open(
                self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW | os.O_APPEND, 0o600
            )
            self.write("start", source=source, build=digest, trial=self.trial, status="incomplete")
        except Exception:
            self.failure = True

    def write(self, kind, **fields):
        if self.fd is None or self.failure:
            return
        try:
            data = (
                json.dumps(
                    dict(
                        event=kind,
                        utc=datetime.now(UTC).isoformat(),
                        elapsed_ms=int((time.monotonic() - self.start) * 1000),
                        **fields,
                    )
                )
                + "\n"
            ).encode()
            if self.size + len(data) > _LIMIT and kind == "line":
                self.truncated = True
                return
            if os.write(self.fd, data) != len(data):
                raise OSError()
            self.size += len(data)
        except Exception:
            self.failure = True

    def feed(self, stream, data):
        try:
            parts = (self.pending[stream] + data).split(b"\n")
            self.pending[stream] = parts.pop()[:8193]
            for line in parts:
                self.line(stream, line)
        except Exception:
            self.failure = True

    def line(self, stream, line):
        self.rows += 1
        if len(line) > 8192:
            self.truncated = True
        text = line[:8192].decode("ascii", "replace").strip()
        fields = dict(stream=stream, seq=self.rows)
        marker = re.fullmatch(r"full-preview-stage(-failed)?:([a-z-]+)(?: exit=(\d{1,3}))?", text)
        if marker and marker[2] in self.stages:
            self.markers = [v for v in self.markers if "warmup-cause" in v] + [text]
            self.stage = marker[2]
            fields["state"] = "failed" if marker[1] else "started"
            if marker[3]:
                fields["exit_code"] = int(marker[3])
        if text in (
            "full-preview-warmup-cause:oom",
            "full-preview-warmup-cause:exited",
            "full-preview-warmup-cause:unhealthy",
            "full-preview-warmup-cause:deadline",
        ):
            if text not in self.markers:
                self.markers.append(text)
            fields["warmup_cause"] = text.split(":")[1]
        if (
            self.stage == "compose-build"
            or text.startswith("target ")
            or re.match(r"^#\d{1,5} ", text)
        ):
            self.stage = "compose-build"
            match = re.match(
                r"#(\d{1,5})\b(?:\s+\[([a-z0-9-]+)(?: [^]\r\n]{0,80})?\]\s*(\w{1,16}))?", text
            )
            if match:
                step = int(match[1])
                fields["step"] = step
                if match[2] in _SERVICES:
                    self.steps[step] = match[2]
                if step in self.steps:
                    fields["service"] = self.steps[step]
                if match[3] in (
                    "RUN",
                    "FROM",
                    "COPY",
                    "ADD",
                    "WORKDIR",
                    "ENV",
                    "ARG",
                    "USER",
                    "load",
                    "resolve",
                    "exporting",
                ):
                    fields["instruction"] = match[3]
                state = re.match(r"#\d+ (DONE|ERROR|CACHED|CANCELED)\b", text)
                if state:
                    fields["state"] = state[1]
            target = re.search(r"\btarget ([a-z0-9-]+): failed to solve", text)
            if target and target[1] in _SERVICES:
                fields["service"] = target[1]
            location = re.fullmatch(r"Dockerfile(?:\.media-inspector)?:(\d{1,5})", text)
            if location:
                fields["dockerfile_line"] = int(location[1])
        lower = text.lower()
        err = (
            _package_error(text)
            or next((v for v in _ERRORS if v in lower), None)
            or _unknown_error(text)
        )
        code = re.search(r"\bexit code: (\d{1,3})\b", lower)
        if code:
            fields["exit_code"] = int(code[1])
        if err or code or fields.get("state") in ("ERROR", "failed"):
            fields["error"] = err or ("process exited" if code else "stage failed")
        self.attribution.observe(self.stage, fields, text)
        if len(fields) == 2:
            fields["omitted"] = True
            self.hidden += 1
        self.write("line", stage=self.stage, **fields)

    def finish(self, status, rc=None):
        try:
            for stream, data in self.pending.items():
                if data:
                    self.line(stream, data)
            self.first, self.service = self.attribution.resolve(status, self.stage, self.steps)
            self.elapsed = int((time.monotonic() - self.start) * 1000)
            self.status = status + (f" (exit {rc})" if type(rc) is int else "")
            self.write(
                "end",
                diagnostic_count=self.attribution.diagnostics,
                status=status,
                exit_code=rc,
                lines=self.rows,
                omitted=self.hidden,
                truncated=self.truncated,
                first=self.first,
            )
        except Exception:
            self.failure = True
        finally:
            if self.fd is not None:
                try:
                    os.close(self.fd)
                except OSError:
                    self.failure = True
                self.fd = None

    def report(self):
        lines = [
            f"Remote startup {self.status}. Build {self.build_id}, elapsed {getattr(self, 'elapsed', 0)} ms.",
            "Terminal failure - " + (self.first or "none captured") + ".",
            f"Sanitized transcript - {'~/.base2-preview-evidence/' + self.trial + '/' + self.path.name if self.path else 'unavailable'}.",
            f"{self.rows} lines processed, {self.hidden} unrecognized lines omitted. Raw text and arguments excluded.",
        ]
        if self.status == "incomplete":
            lines.append("Capture interrupted or still running.")
        if not self.rows:
            lines.append("Missing remote output.")
        if self.truncated:
            lines.append("Capture truncated.")
        if self.failure:
            lines.append("Capture failed. Evidence may be incomplete.")
        if self.service:
            lines.append(
                "Targeted check in a separately approved staging build with the same source and environment - docker compose --progress plain --profile celery --profile media-scan -f development.docker.yml build "
                + self.service
            )
        if self.first:
            lines.append(
                "Offline capture check - python -m unittest digital_ocean.tests.test_preview_build_evidence"
            )
        return "\n".join(lines)


def run_bootstrap(argv, timeout, evidence):
    """Drain both streams without storing command text, credentials or unbounded output."""
    end = time.monotonic() + timeout
    tail = bytearray()
    try:
        with subprocess.Popen(
            argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL
        ) as proc:
            try:
                with selectors.DefaultSelector() as selector:
                    selector.register(proc.stdout, selectors.EVENT_READ, "stdout")
                    selector.register(proc.stderr, selectors.EVENT_READ, "stderr")
                    while selector.get_map():
                        remaining = end - time.monotonic()
                        if remaining <= 0 or not (events := selector.select(remaining)):
                            raise subprocess.TimeoutExpired(["ssh"], timeout)
                        for key, _ in events:
                            data = os.read(key.fd, 65536)
                            if not data:
                                selector.unregister(key.fd)
                                continue
                            evidence.feed(key.data, data)
                            if key.data == "stdout":
                                tail.extend(data)
                                del tail[:-16384]
                rc = proc.wait(timeout=max(0, end - time.monotonic()))
            except BaseException:
                proc.kill()
                raise
    except subprocess.TimeoutExpired:
        evidence.finish("timeout")
        raise subprocess.TimeoutExpired(
            ["ssh"], timeout, stderr="\n".join(evidence.markers)
        ) from None
    except BaseException:
        evidence.finish("interrupted")
        raise
    evidence.finish("failed" if rc else "completed", rc)
    receipt = tail.decode("utf-8", "replace") if rc == 0 else ""
    return subprocess.CompletedProcess(["ssh"], rc, receipt, "\n".join(evidence.markers))
