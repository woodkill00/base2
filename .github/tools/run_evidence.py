"""Bounded Linux CI receipts. No raw logs, command arguments, or environment."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import selectors
import signal
import stat
import subprocess
import tempfile
import time

VISUAL_SIGNALS = (
    "invalid-reference-set", "missing-reference-set", "sequence-reference-environment-mismatch",
    "snapshot mismatch", "screenshot mismatch", "sequence comparison budget exceeded",
    "invalid sequence environment evidence", "reference mutated", "font alias changed",
)
VISUAL_PATTERN = re.compile(b"|".join(re.escape(v.encode("ascii")) for v in VISUAL_SIGNALS))
LANES = {"backend", "integration", "postgres", "frontend", "visual", "security"}
LIMIT = 2**20
MAX_STEPS = 32
MAX_SECURITY_OUTCOMES = 48
RESULTS = {"success", "failure", "cancelled", "skipped", "timed_out", "missing", "running"}
PATTERN = re.compile(
    rb"(?P<timeout>timed out|timeouterror|timeout of [0-9]+ms exceeded)|(?P<resource>out of memory|no space left)"
    rb"|(?P<assertion>assertionerror|expect\(|assertion failed)"
    rb"|(?P<snapshot>invalid-reference-set|snapshot mismatch|screenshot mismatch)"
    rb"|(?P<dependency>modulenotfounderror|cannot find module|could not resolve)"
    rb"|(?P<compile>failed to compile|syntaxerror|error ts[0-9]+)"
    rb"|(?P<test>^failed |[1-9][0-9]{0,7} failed\b)|(?P<error>\berror\b)", re.I | re.M)


# Only these labels and numeric projections can leave the runner.
LABELS = {
    "frontend": ("unit", "build", "account", "settings", "workspace", "media_hc",
                 "operations_hc", "layout", "volcano", "journeys", "modules", "storybook"),
    "visual": ("native_matrix",),
    "postgres": ("organization_audit", "settings_concurrency"),
    "backend": ("ruff", "acceptance_contracts", "screenshot_archive", "recovery",
                "mypy", "unit", "django_migrations"),
    "integration": ("api_migrations", "django_migrations", "api_core", "optional_modules",
                    "email_outbox", "restricted_media", "workspace_restore"),
}
COUNTS = ("passed", "failed", "skipped", "errors", "xfailed", "xpassed")
TESTS = re.compile(rb"(?<![0-9])([0-9]{1,6}) (passed|failed|skipped|errors|xfailed|xpassed)\b")
TS = re.compile(rb"\berror (TS[0-9]{4,5})\b", re.I)


def details(output):
    totals = {}
    for match in TESTS.finditer(output):
        totals[match[2].decode("ascii")] = int(match[1])
    typescript = TS.search(output)
    return totals, typescript[1].decode("ascii").upper() if typescript else None


def project(row, lane):
    names = LABELS.get(lane, ())
    index = row["step"] - 1
    row["check"] = names[index] if index < len(names) else "command"
    if row["result"] in {"success","skipped"} and row.get("outcome") not in {"failure","cancelled"}:
        return
    if row.get("missing"):
        hint = "Check runner termination and the original job outcome."
    elif lane == "security":
        hint = "Inspect this attempt's scanner evidence and the failing workflow step."
    elif row["result"] in {"timed_out","cancelled"}:
        hint = "Check the deadline and the last completed step before retrying."
    elif row["firstError"] == "resource":
        hint = "Check runner disk and memory limits."
    elif row["firstError"] == "dependency":
        hint = "Verify locked dependencies and runtime versions."
    elif row["typescript"] or row["check"] in {"build","storybook","mypy"}:
        hint = "Reproduce the pinned build and inspect the first compiler diagnostic."
    elif lane == "visual" or lane == "frontend" and index >= 2:
        hint = "Compare the matching attempt's browser report and approved references."
    elif lane in {"postgres","integration"}:
        hint = "Check database setup, migration status and the integration test receipt."
    elif row["check"] in {"ruff","recovery","acceptance_contracts","screenshot_archive"}:
        hint = "Reproduce this exact contract or lint check at the pinned revision."
    else:
        hint = "Inspect the matching attempt's test receipt and reproduce the failed check."
    row["followUp"] = hint


def write(folder, name, value):
    folder.mkdir(mode=0o700, exist_ok=True)
    if folder.resolve() != folder or folder.stat().st_uid != os.geteuid():
        raise ValueError
    with tempfile.NamedTemporaryFile(dir=folder, delete=False) as out:
        out.write(json.dumps(value, separators=(",", ":"), allow_nan=False).encode("ascii"))
    os.replace(out.name, folder/name)


def record(step, result, code=None, category=None, truncated=False, counts=None, ts=None, signal=None):
    return dict(step=step, result=result, returnCode=code, firstError=category,
                truncated=truncated, testCounts=counts or {}, typescript=ts, visualSignal=signal)


def load(folder, step):
    try:
        fd = os.open(folder/f"step-{step}.json", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as src:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise ValueError
            row = json.loads(src.read(1025))
        status, code, category, truncated = (row[k] for k in ("result","returnCode","firstError","truncated"))
        counts, ts = row["testCounts"], row["typescript"]
        signal = row["visualSignal"]
        if (signal not in (None, *VISUAL_SIGNALS) or
                row != record(step, status, code, category, truncated, counts, ts, signal)
                or type(counts) is not dict or set(counts) - set(COUNTS)
                or any(type(n) is not int or not 0 <= n <= 999999 for n in counts.values())
                or (ts is not None and not re.fullmatch("TS[0-9]{4,5}",ts))
                or status not in RESULTS or type(truncated) is not bool
                or (category is not None and type(category) is not str)
                or category not in (None, *PATTERN.groupindex, "exit", "spawn", "signal")
                or (code is not None and not (type(code) is int and 0 <= code <= 255))):
            raise ValueError
        return record(step, status, code, category, truncated, counts, ts, signal)
    except (OSError, KeyError, ValueError, TypeError, RecursionError):
        return record(step, "missing")


def finalize(folder, lane, status, outcomes):
    outcome_limit = MAX_SECURITY_OUTCOMES if lane == "security" else MAX_STEPS
    if status not in RESULTS - {"running"} or len(outcomes) > outcome_limit:
        raise ValueError
    rows = []
    indices = range(1, len(outcomes)+1) if outcomes else [
        i for i in range(1, MAX_STEPS+1) if (folder/f"step-{i}.json").exists()]
    for i in indices:
        actual = outcomes[i-1] if outcomes else ""
        row = record(i, actual or "missing") if lane == "security" else load(folder, i)
        if actual and actual not in RESULTS:
            raise ValueError
        if row["result"] == "missing" and actual == "skipped":
            row["result"] = "skipped"
        row["missing"] = row["result"] in {"missing","running"}
        row["outcome"] = actual or None
        project(row, lane)
        rows.append(row)
    failed = next((r for r in rows if r["result"] in {"failure","cancelled","timed_out"}
                   or r["outcome"] in {"failure","cancelled","timed_out"}), None)
    write(folder,"summary.json",dict(version=1, lane=lane, jobStatus=status, steps=rows,
          evidenceMode="outcome_only" if lane == "security" else "command",
          firstFailedStep=failed["step"] if failed else None,
          missing=not rows or any(r["missing"] for r in rows) or
          (status in {"failure","cancelled","timed_out"} and not failed),
          truncated=any(r["truncated"] for r in rows)))


def unavailable(step, code):
    try:
        print(json.dumps(dict(step=step, returnCode=code, missing=True)))
    except OSError:
        pass


# Native Playwright failure headers identify the first reported failed case. Never
# publish case titles, paths, assertion details, frame names, or raw output.
ANSI = re.compile(rb"\x1b\[[0-?]*[ -/]*[@-~]")
NATIVE = re.compile(
    rb"^\s*[1-9][0-9]{0,3}\) \[(chromium(?:-[a-z0-9-]+)?|webkit(?:-[a-z0-9-]+)?|firefox(?:-[a-z0-9-]+)?)\] "
    rb"[^\r\n]{1,350}?\.spec\.[cm]?[jt]s:([1-9][0-9]{0,5}):[0-9]{1,4} "
    rb"\xe2\x80\xba",
)
WORKSPACE_SIGNALS = (
    (rb"invalid-reference-set|missing-reference-set|sequence-reference-environment-mismatch|needs an independently approved reference", "sequence-binding"),
    (rb"sequence comparison budget exceeded|invalid sequence environment evidence|reference mutated|font alias changed", "sequence-diagnostic"),
    (rb"snapshot mismatch|screenshot mismatch|Expected an image|different pixels", "image-comparison"),
)

class NativeEvidence:
    def __init__(self, workspace=False):
        self.workspace = workspace
        self.tail = b""
        self.case = None
        self.cause = None
        self.closed = False

    def feed(self, chunk):
        lines = (self.tail + chunk).split(b"\n")
        self.tail = lines.pop()[-2048:]
        for line in lines:
            line = ANSI.sub(b"", line[:8192])
            match = NATIVE.match(line)
            if match:
                if self.case is not None:
                    self.closed = True
                else:
                    # A source line and browser family are sufficient to locate the
                    # case on the exact revision without leaking dynamic titles.
                    browser, loc = match.groups()
                    self.case = {"browser": browser.split(b"-")[0].decode(), "line": int(loc)}
                continue
            if self.case is None or self.closed or (self.cause and self.cause != "image-comparison"):
                continue
            if re.search(rb"TimeoutError:|Test timeout of [0-9]+ms exceeded", line):
                self.cause = "native-timeout"
            else:
                for pattern, label in WORKSPACE_SIGNALS:
                    if self.cause is None and re.search(pattern, line, re.I):
                        self.cause = label
                        break
                # In Workspace an image assertion alone is not proof about
                # a still or sequence. Name still only on a direct native call.
                if self.workspace and re.search(rb"toHaveScreenshot", line) and self.cause in (None, "image-comparison"):
                    self.cause = "still-image-assertion"

    def publish(self, step, code, reason, native_exit):
        self.feed(b"\n")
        row = {"step": step, "returnCode": code, "nativeExit": native_exit, "case": self.case,
               "cause": reason or self.cause or "unclassified"}
        # This allowlisted console record survives failed receipt writes/uploads.
        try:
            print("base2-first-native " + json.dumps(row,separators=(",",":")),flush=True)
        except OSError:
            pass



# Keep this diagnostic separate from the command record and its verdict.
# Playwright output is untrusted; forward only a uniquely paired hash.
SEQUENCE_STEPS = frozenset({5, 6, 9, 10})
SEQ_PREFIX = b"sequence-environment-evidence "
MISMATCH_PREFIX = b"sequence-reference-environment-mismatch "
SEQ_LINE = 16384
SEQ_ROWS = 512
DIGEST = re.compile(r"[0-9a-f]{64}")


def sequence_json(src):
    def unique(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError
            obj[key] = value
        return obj
    def invalid(_):
        raise ValueError
    return json.loads(src, object_pairs_hook=unique, parse_constant=invalid)


def seq_keys(obj, core, extra=()):
    if type(obj) is not dict or not set(core) <= set(obj) <= {*core, *extra}:
        raise ValueError


def seq_token(v, pattern, length=96):
    if type(v) is not str or len(v) > length or not re.fullmatch(pattern, v):
        raise ValueError
    return v


def sequence_preimage(raw):
    if type(raw) is not str or len(raw.encode("utf-8")) > 4096:
        raise ValueError
    d = sequence_json(raw)
    opt = ("browser", "locale", "timezone", "touch", "colorScheme", "forcedColors", "deviceScaleFactor")
    seq_keys(d, ("environment", "runtime"), opt)
    e, r = d["environment"], d["runtime"]
    seq_keys(e, ("lang", "dir", "fontSize", "forced", "light", "motion", "layout"))
    language = r"[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*"
    seq_token(e["lang"], language, 35)
    seq_token(e["fontSize"], r"[0-9]{1,4}(?:\.[0-9]{1,8})?px", 20)
    if (e["dir"] not in ("", "ltr", "rtl") or e["layout"] not in (None, "off", "sides", "bottom")
            or any(type(e[k]) is not bool for k in ("forced", "light", "motion"))):
        raise ValueError
    versions = ("browserVersion", "kernel", "node", "runnerImage", "runnerVersion")
    seq_keys(r, (*versions, "platform", "architecture", "fontsHash"))
    for k in versions:
        seq_token(r[k], r"[A-Za-z0-9][A-Za-z0-9._+-]*")
    seq_token(r["fontsHash"], DIGEST, 64)
    if r["platform"] not in ("linux", "darwin", "win32") or r["architecture"] not in ("x64", "arm64"):
        raise ValueError
    for k, allowed in (("browser", ("chromium", "firefox", "webkit")), ("timezone", ("UTC",)),
                       ("colorScheme", ("dark", "light", "no-preference", None)),
                       ("forcedColors", ("active", "none", None))):
        if k in d and d[k] not in allowed:
            raise ValueError
    if "locale" in d:
        seq_token(d["locale"], language, 35)
    if "touch" in d and type(d["touch"]) is not bool:
        raise ValueError
    if "deviceScaleFactor" in d and (type(v := d["deviceScaleFactor"]) not in (int, float) or not 0 < v <= 8):
        raise ValueError
    # Hash the exact UTF-8 Node emitted, never a JSON reserialization.
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class SequenceRuntimeEvidence:
    def __init__(self):
        self.tail = b""
        self.discard = False
        self.bad = False
        self.count = 0
        self.preimages = set()
        self.pairs = set()

    def feed(self, chunk):
        # Discard the remainder of overlong lines, even if a later chunk
        # starts with what looks like a legitimate record.
        parts = chunk.split(b"\n")
        for i, part in enumerate(parts):
            final = i < len(parts) - 1
            if self.discard:
                if final:
                    self.discard = False
                continue
            line = self.tail + part
            self.tail = b""
            if len(line) > SEQ_LINE:
                if line.lstrip(b" \t").startswith((SEQ_PREFIX, MISMATCH_PREFIX)):
                    self.bad = True
                self.discard = not final
            elif final:
                self.accept(line)
            else:
                self.tail = line

    def accept(self, line):
        line = line.rstrip(b"\r").lstrip(b" \t")
        tag = next((mark for mark in (SEQ_PREFIX, MISMATCH_PREFIX) if line.startswith(mark)), None)
        if tag is None or self.bad:
            return
        self.count += 1
        if self.count > SEQ_ROWS:
            self.bad = True
            return
        try:
            d = sequence_json(line[len(tag):].decode("utf-8", "strict"))
            if type(d) is not dict or type(d.get("schemaVersion")) is not int or d["schemaVersion"] != 1:
                raise ValueError
            if tag == SEQ_PREFIX:
                seq_keys(d, ("schemaVersion", "environmentHash", "serializedPreimage"))
                h = seq_token(d["environmentHash"], DIGEST, 64)
                if h != sequence_preimage(d["serializedPreimage"]):
                    raise ValueError
                self.preimages.add(h)
            else:
                seq_keys(d, ("schemaVersion", "state", "expectedEnvironment", "actualEnvironment"))
                state = seq_token(d["state"], r"[a-z0-9-]{1,90}", 90)
                expected = seq_token(d["expectedEnvironment"], DIGEST, 64)
                actual = seq_token(d["actualEnvironment"], DIGEST, 64)
                if expected == actual:
                    raise ValueError
                self.pairs.add((state, expected, actual))
        except (ValueError, TypeError, RecursionError):
            self.bad = True

    def report(self, step, env):
        self.feed(b"\n")
        try:
            source = seq_token(env.get("GITHUB_SHA"), r"[0-9a-f]{40}", 40)
            run = seq_token(env.get("GITHUB_RUN_ID"), r"[1-9][0-9]{0,19}", 20)
            attempt = seq_token(env.get("GITHUB_RUN_ATTEMPT"), r"[1-9][0-9]{0,8}", 9)
        except ValueError:
            return {"step": step, "status": "unavailable-source"}
        row = dict(step=step, source=source, run=run, attempt=attempt)
        if self.bad:
            return dict(row, status="invalid-or-over-budget")
        if len(self.pairs) > 1:
            return dict(row, status="ambiguous")
        if not self.pairs:
            return dict(row, status="mismatch-not-observed")
        _, expected, actual = next(iter(self.pairs))
        if actual not in self.preimages:
            return dict(row, status="actual-preimage-unavailable")
        # A suite-level observation only, not association with the first
        # failing case or proof the expected hash belongs to an approval.
        return dict(row, status="observed-suite-environment-mismatch",
                    expectedEnvironment=expected, actualEnvironment=actual)


def execute(folder, step, command, timeout, lane):
    if not command or not 1 <= step <= MAX_STEPS or not 1 <= timeout <= 21600:
        raise ValueError
    name = f"step-{step}.json"
    # Evidence is supplemental. Never skip the real check for a receipt failure.
    try:
        writable = folder is not None and folder.is_absolute() and not (folder/name).exists()
        if writable:
            write(folder, name, record(step, "running", truncated=True))
    except Exception:
        writable = False
    interrupted = []
    def cancel(number, _):
        if not interrupted:
            interrupted.append(number)
    previous = {s:signal.signal(s,cancel) for s in (signal.SIGTERM,signal.SIGINT)}
    proc = None
    output = bytearray()
    native = NativeEvidence(workspace=lane == "frontend" and LABELS["frontend"][step-1:step] == ("workspace",)) if lane in {"frontend", "visual"} else None
    sequence = SequenceRuntimeEvidence() if lane == "frontend" and step in SEQUENCE_STEPS else None
    marker_tail = b""
    first_visual = None
    truncated = False
    end = time.monotonic() + timeout
    reason = None
    try:
        try:
            proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    start_new_session=True)
        except OSError:
            try:
                if writable:
                    write(folder, name, record(step, "failure", 127, "spawn"))
                else:
                    unavailable(step,127)
            except Exception:
                unavailable(step,127)
            return 127
        with proc.stdout, selectors.DefaultSelector() as sel:
            sel.register(proc.stdout, selectors.EVENT_READ)
            while True:
                if interrupted or time.monotonic() >= end:
                    reason = "cancelled" if interrupted else "timed_out"
                    truncated = True
                    break
                if sel.get_map() and sel.select(0.1):
                    chunk = os.read(proc.stdout.fileno(), 65536)
                    if not chunk:
                        sel.unregister(proc.stdout)
                    if native is not None:
                        native.feed(chunk)
                    if sequence is not None:
                        sequence.feed(chunk)
                    if lane in ("frontend","visual") and not first_visual:
                        window = marker_tail + chunk
                        match = VISUAL_PATTERN.search(window)
                        if match:
                            first_visual = match[0].decode("ascii")
                            try:
                                print(json.dumps({"step":step,"visualSignal":first_visual}),flush=True)
                            except OSError:
                                pass
                        marker_tail = window[-64:]
                    output.extend(chunk)
                    if len(output) > LIMIT:
                        truncated = True
                        del output[LIMIT//2:len(output)-LIMIT//2]
                if not sel.get_map():
                    try:
                        proc.wait(timeout=0.1)
                        break
                    except subprocess.TimeoutExpired:
                        pass
    finally:
        if proc and (reason or proc.poll() is None):
            for sig in (signal.SIGTERM, signal.SIGKILL):
                try:
                    os.killpg(proc.pid,sig)
                except ProcessLookupError:
                    break
                if sig == signal.SIGTERM:
                    time.sleep(0.2)
            proc.wait(timeout=2)
        for sig, handler in previous.items():
            signal.signal(sig,handler)
    code = proc.returncode
    if reason == "cancelled":
        code = 128 + interrupted[0]
    elif reason == "timed_out":
        code = 124
    elif code < 0:
        code = 128 - code
    status = reason or {0:"success",124:"timed_out",130:"cancelled",143:"cancelled"}.get(code,"failure")
    if native is not None and code:
        native.publish(step, code, reason, proc.returncode)
    if sequence is not None and code:
        try:
            print("base2-sequence-runtime " + json.dumps(sequence.report(step, os.environ),
                                                        separators=(",", ":")), flush=True)
        except OSError:
            pass
    if not writable:
        unavailable(step,code)
        return code
    try:
        if truncated and len(output) == LIMIT:
            output[LIMIT//2:LIMIT//2] = b"\n"
        match = PATTERN.search(output) if code else None
        category = (match.lastgroup if match else {"timed_out":"timeout","cancelled":"signal",
                                                    "failure":"exit"}.get(status))
        if first_visual and code and not reason:
            category = "snapshot"
        row = record(step,status,code,category,truncated,*details(output),signal=first_visual)
        write(folder, name, row)
        project(row,lane)
        print(json.dumps(row,separators=(",",":")))
    except Exception:
        unavailable(step,code)
    return code


def main():
    class SafeParser(argparse.ArgumentParser):
        def error(self, message):
            raise ValueError
    parser = SafeParser(allow_abbrev=False)
    parser.add_argument("--lane",required=True)
    parser.add_argument("--output",type=Path)
    parser.add_argument("--step",type=int,default=1)
    parser.add_argument("--timeout",type=int,default=21600)
    parser.add_argument("--finalize",action="store_true")
    parser.add_argument("--status",default="missing")
    parser.add_argument("--outcomes",default="")
    parser.add_argument("command",nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if args.output is None and os.environ.get("RUNNER_TEMP"):
        args.output = Path(os.environ["RUNNER_TEMP"])/"base2-run"
    if args.lane not in LANES:
        raise ValueError
    if args.finalize:
        if args.output is None or not args.output.is_absolute():
            raise ValueError
        finalize(args.output,args.lane,args.status,args.outcomes.split(",") if args.outcomes else [])
        return 0
    return execute(args.output,args.step,args.command[1:] if args.command[:1] == ["--"] else args.command,
                   args.timeout, args.lane)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception:
        print("CI evidence unavailable")
        raise SystemExit(125)
