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


# Only these labels, numeric projections, and the narrowly verified backend
# source diagnostic identities below can leave the runner.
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
    elif row.get("backendDiagnostics"):
        hint = "Inspect the verified source locations and diagnostic codes at the exact revision."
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


def record(step, result, code=None, category=None, truncated=False, counts=None, ts=None, signal=None,
           diagnostics=None):
    row = dict(step=step, result=result, returnCode=code, firstError=category,
               truncated=truncated, testCounts=counts or {}, typescript=ts, visualSignal=signal)
    if diagnostics:
        row["backendDiagnostics"] = diagnostics
    return row


def load(folder, step, lane=None):
    tool = backend_tool(lane, step)
    try:
        fd = os.open(folder/f"step-{step}.json", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as src:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise ValueError
            if tool:
                raw = src.read(BACKEND_RECORD_LIMIT + 1)
                if len(raw) > BACKEND_RECORD_LIMIT:
                    raise ValueError
                row = sequence_json(raw)
            else:
                row = json.loads(src.read(1025))
        status, code, category, truncated = (row[k] for k in ("result","returnCode","firstError","truncated"))
        counts, ts = row["testCounts"], row["typescript"]
        signal = row["visualSignal"]
        diagnostics = row.get("backendDiagnostics")
        if "backendDiagnostics" in row and (not tool or status != "failure"
                or type(code) is not int or not 1 <= code <= 255
                or not backend_diagnostics_valid(diagnostics, tool)):
            raise ValueError
        if (signal not in (None, *VISUAL_SIGNALS) or
                row != record(step, status, code, category, truncated, counts, ts, signal, diagnostics)
                or type(counts) is not dict or set(counts) - set(COUNTS)
                or any(type(n) is not int or not 0 <= n <= 999999 for n in counts.values())
                or (ts is not None and not re.fullmatch("TS[0-9]{4,5}",ts))
                or status not in RESULTS or type(truncated) is not bool
                or (category is not None and type(category) is not str)
                or category not in (None, *PATTERN.groupindex, "exit", "spawn", "signal")
                or (code is not None and not (type(code) is int and 0 <= code <= 255))):
            raise ValueError
        return record(step, status, code, category, truncated, counts, ts, signal, diagnostics)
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
        row = record(i, actual or "missing") if lane == "security" else load(folder, i, lane)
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

# Allow only actual rule/error identities registered by the pinned Ruff 0.6.9
# and Mypy 1.11.2 releases. Refresh alongside an intentional tool pin change.
RUFF_CODES = frozenset("""
    A001 A002 A003 A004 A005 A006 AIR001 ANN001 ANN002 ANN003 ANN101 ANN102 ANN201 ANN202 ANN204
    ANN205 ANN206 ANN401 ARG001 ARG002 ARG003 ARG004 ARG005 ASYNC100 ASYNC105 ASYNC109 ASYNC110
    ASYNC115 ASYNC116 ASYNC210 ASYNC220 ASYNC221 ASYNC222 ASYNC230 ASYNC251 B002 B003 B004 B005
    B006 B007 B008 B009 B010 B011 B012 B013 B014 B015 B016 B017 B018 B019 B020 B021 B022 B023 B024
    B025 B026 B027 B028 B029 B030 B031 B032 B033 B034 B035 B039 B901 B904 B905 B909 BLE001 C400
    C401 C402 C403 C404 C405 C406 C408 C409 C410 C411 C413 C414 C415 C416 C417 C418 C419 C420 C901
    COM812 COM818 COM819 CPY001 D100 D101 D102 D103 D104 D105 D106 D107 D200 D201 D202 D203 D204
    D205 D206 D207 D208 D209 D210 D211 D212 D213 D214 D215 D300 D301 D400 D401 D402 D403 D404 D405
    D406 D407 D408 D409 D410 D411 D412 D413 D414 D415 D416 D417 D418 D419 DJ001 DJ003 DJ006 DJ007
    DJ008 DJ012 DJ013 DOC201 DOC202 DOC402 DOC403 DOC501 DOC502 DTZ001 DTZ002 DTZ003 DTZ004 DTZ005
    DTZ006 DTZ007 DTZ011 DTZ012 E101 E111 E112 E113 E114 E115 E116 E117 E201 E202 E203 E204 E211
    E221 E222 E223 E224 E225 E226 E227 E228 E231 E241 E242 E251 E252 E261 E262 E265 E266 E271 E272
    E273 E274 E275 E301 E302 E303 E304 E305 E306 E401 E402 E501 E502 E701 E702 E703 E711 E712 E713
    E714 E721 E722 E731 E741 E742 E743 E902 E999 EM101 EM102 EM103 ERA001 EXE001 EXE002 EXE003
    EXE004 EXE005 F401 F402 F403 F404 F405 F406 F407 F501 F502 F503 F504 F505 F506 F507 F508 F509
    F521 F522 F523 F524 F525 F541 F601 F602 F621 F622 F631 F632 F633 F634 F701 F702 F704 F706 F707
    F722 F811 F821 F822 F823 F841 F842 F901 FA100 FA102 FAST001 FAST002 FAST003 FBT001 FBT002
    FBT003 FIX001 FIX002 FIX003 FIX004 FLY001 FLY002 FURB101 FURB103 FURB105 FURB110 FURB113
    FURB116 FURB118 FURB129 FURB131 FURB132 FURB136 FURB140 FURB142 FURB145 FURB148 FURB152
    FURB154 FURB157 FURB161 FURB163 FURB164 FURB166 FURB167 FURB168 FURB169 FURB171 FURB177
    FURB180 FURB181 FURB187 FURB188 FURB192 G001 G002 G003 G004 G010 G101 G201 G202 I001 I002
    ICN001 ICN002 ICN003 INP001 INT001 INT002 INT003 ISC001 ISC002 ISC003 LOG001 LOG002 LOG007
    LOG009 N801 N802 N803 N804 N805 N806 N807 N811 N812 N813 N814 N815 N816 N817 N818 N999 NPY001
    NPY002 NPY003 NPY201 PD002 PD003 PD004 PD007 PD008 PD009 PD010 PD011 PD012 PD013 PD015 PD101
    PD901 PERF101 PERF102 PERF203 PERF401 PERF402 PERF403 PGH003 PGH004 PGH005 PIE790 PIE794
    PIE796 PIE800 PIE804 PIE807 PIE808 PIE810 PLC0105 PLC0131 PLC0132 PLC0205 PLC0206 PLC0208
    PLC0414 PLC0415 PLC1901 PLC2401 PLC2403 PLC2701 PLC2801 PLC3002 PLE0100 PLE0101 PLE0115
    PLE0116 PLE0117 PLE0118 PLE0237 PLE0241 PLE0302 PLE0303 PLE0304 PLE0305 PLE0307 PLE0308
    PLE0309 PLE0604 PLE0605 PLE0643 PLE0704 PLE1132 PLE1141 PLE1142 PLE1205 PLE1206 PLE1300
    PLE1307 PLE1310 PLE1507 PLE1519 PLE1520 PLE1700 PLE2502 PLE2510 PLE2512 PLE2513 PLE2514
    PLE2515 PLE4703 PLR0124 PLR0133 PLR0202 PLR0203 PLR0206 PLR0402 PLR0904 PLR0911 PLR0912
    PLR0913 PLR0914 PLR0915 PLR0916 PLR0917 PLR1702 PLR1704 PLR1711 PLR1714 PLR1716 PLR1722
    PLR1730 PLR1733 PLR1736 PLR2004 PLR2044 PLR5501 PLR6104 PLR6201 PLR6301 PLW0108 PLW0120
    PLW0127 PLW0128 PLW0129 PLW0131 PLW0133 PLW0177 PLW0211 PLW0245 PLW0406 PLW0602 PLW0603
    PLW0604 PLW0642 PLW0711 PLW1501 PLW1508 PLW1509 PLW1510 PLW1514 PLW1641 PLW2101 PLW2901
    PLW3201 PLW3301 PT001 PT002 PT003 PT004 PT005 PT006 PT007 PT008 PT009 PT010 PT011 PT012 PT013
    PT014 PT015 PT016 PT017 PT018 PT019 PT020 PT021 PT022 PT023 PT024 PT025 PT026 PT027 PTH100
    PTH101 PTH102 PTH103 PTH104 PTH105 PTH106 PTH107 PTH108 PTH109 PTH110 PTH111 PTH112 PTH113
    PTH114 PTH115 PTH116 PTH117 PTH118 PTH119 PTH120 PTH121 PTH122 PTH123 PTH124 PTH201 PTH202
    PTH203 PTH204 PTH205 PTH206 PTH207 PYI001 PYI002 PYI003 PYI004 PYI005 PYI006 PYI007 PYI008
    PYI009 PYI010 PYI011 PYI012 PYI013 PYI014 PYI015 PYI016 PYI017 PYI018 PYI019 PYI020 PYI021
    PYI024 PYI025 PYI026 PYI029 PYI030 PYI032 PYI033 PYI034 PYI035 PYI036 PYI041 PYI042 PYI043
    PYI044 PYI045 PYI046 PYI047 PYI048 PYI049 PYI050 PYI051 PYI052 PYI053 PYI054 PYI055 PYI056
    PYI057 PYI058 PYI059 PYI062 PYI063 PYI064 PYI066 Q000 Q001 Q002 Q003 Q004 RET501 RET502 RET503
    RET504 RET505 RET506 RET507 RET508 RSE102 RUF001 RUF002 RUF003 RUF005 RUF006 RUF007 RUF008
    RUF009 RUF010 RUF012 RUF013 RUF015 RUF016 RUF017 RUF018 RUF019 RUF020 RUF021 RUF022 RUF023
    RUF024 RUF026 RUF027 RUF028 RUF029 RUF030 RUF031 RUF032 RUF033 RUF034 RUF100 RUF101 RUF200
    RUF900 RUF901 RUF902 RUF903 RUF911 RUF920 RUF921 RUF950 S101 S102 S103 S104 S105 S106 S107
    S108 S110 S112 S113 S201 S202 S301 S302 S303 S304 S305 S306 S307 S308 S310 S311 S312 S313 S314
    S315 S316 S317 S318 S319 S320 S321 S323 S324 S401 S402 S403 S404 S405 S406 S407 S408 S409 S411
    S412 S413 S415 S501 S502 S503 S504 S505 S506 S507 S508 S509 S601 S602 S603 S604 S605 S606 S607
    S608 S609 S610 S611 S612 S701 S702 SIM101 SIM102 SIM103 SIM105 SIM107 SIM108 SIM109 SIM110
    SIM112 SIM113 SIM114 SIM115 SIM116 SIM117 SIM118 SIM201 SIM202 SIM208 SIM210 SIM211 SIM212
    SIM220 SIM221 SIM222 SIM223 SIM300 SIM401 SIM910 SIM911 SLF001 SLOT000 SLOT001 SLOT002 T100
    T201 T203 TCH001 TCH002 TCH003 TCH004 TCH005 TCH010 TD001 TD002 TD003 TD004 TD005 TD006 TD007
    TID251 TID252 TID253 TRY002 TRY003 TRY004 TRY201 TRY300 TRY301 TRY302 TRY400 TRY401 UP001
    UP003 UP004 UP005 UP006 UP007 UP008 UP009 UP010 UP011 UP012 UP013 UP014 UP015 UP017 UP018
    UP019 UP020 UP021 UP022 UP023 UP024 UP025 UP026 UP027 UP028 UP029 UP030 UP031 UP032 UP033
    UP034 UP035 UP036 UP037 UP038 UP039 UP040 UP041 UP042 UP043 W191 W291 W292 W293 W391 W505 W605
    YTT101 YTT102 YTT103 YTT201 YTT202 YTT203 YTT204 YTT301 YTT302 YTT303
""".split())
MYPY_CODES = frozenset("""
    abstract annotation-unchecked arg-type assert-type assignment attr-defined await-not-async
    call-arg call-overload comparison-overlap dict-item empty-body exit-return explicit-override
    func-returns-value has-type ignore-without-code import import-not-found import-untyped index
    list-item literal-required method-assign misc mutable-override name-defined name-match
    narrowed-type-not-subtype no-any-return no-any-unimported no-overload-impl no-redef
    no-untyped-call no-untyped-def operator overload-overlap override possibly-undefined
    prop-decorator redundant-cast redundant-expr redundant-self return return-value safe-super
    str-bytes-safe str-format syntax top-level-await truthy-bool truthy-function truthy-iterable
    type-abstract type-arg type-var typeddict-item typeddict-unknown-key unimported-reveal
    union-attr unreachable unused-awaitable unused-coroutine unused-ignore used-before-def
    valid-newtype valid-type var-annotated
""".split())

# Only backend Ruff (step 1) and Mypy (step 5) may emit these source locations.
# A location is an index into the checked-out public source tree, not text copied
# from a diagnostic message. Unknown codes/paths and incomplete lines are dropped.
BACKEND_DIAGNOSTIC_LIMIT = 3
BACKEND_CANDIDATE_LIMIT = 32
BACKEND_LINE_LIMIT = 4096
BACKEND_PATH_LIMIT = 160
BACKEND_RECORD_LIMIT = 2048
BACKEND_PATH = re.compile(
    r"(?:api|django)/(?:[A-Za-z0-9_][A-Za-z0-9_.-]*/)*[A-Za-z0-9_][A-Za-z0-9_.-]*\.py"
)
BACKEND_RUFF = re.compile(
    rb"(?P<path>[^:\r\n]+):(?P<line>[1-9][0-9]{0,5}):(?P<column>[1-9][0-9]{0,5}): "
    rb"(?P<code>[A-Z0-9]{4,8}) [^\r\n]*"
)
BACKEND_MYPY = re.compile(
    rb"(?P<path>[^:\r\n]+):(?P<line>[1-9][0-9]{0,5})"
    rb"(?::(?P<column>[0-9]{1,6}))?: error: [^\r\n]*  \[(?P<code>[a-z-]{1,36})\]"
)


def backend_tool(lane, step):
    return {1: "ruff", 5: "mypy"}.get(step) if lane == "backend" else None


def backend_path(path):
    return type(path) is str and len(path) <= BACKEND_PATH_LIMIT and BACKEND_PATH.fullmatch(path) is not None


def backend_row_valid(row, tool):
    if (type(row) is not dict or set(row) != {"path", "line", "column", "code"}
            or not backend_path(row["path"]) or type(row["line"]) is not int
            or not 1 <= row["line"] <= 999999 or type(row["code"]) is not str):
        return False
    col = row["column"]
    if tool == "ruff":
        return type(col) is int and 1 <= col <= 999999 and row["code"] in RUFF_CODES
    if tool == "mypy":
        return (col is None or type(col) is int and 0 <= col <= 999999) and row["code"] in MYPY_CODES
    return False


def tracked_backend_paths(paths):
    """Admit only regular blob identities at HEAD, never index/untracked paths.

    Query at most 32 exact literal .py paths: git ls-tree is deliberately not
    recursive, so even a directory named *.py cannot expand the output.
    """
    if not paths or len(paths) > BACKEND_CANDIDATE_LIMIT or any(not backend_path(p) for p in paths):
        return set()
    root = Path(__file__).resolve().parents[2]
    try:
        result = subprocess.run(
            ["git", "--no-pager", "--no-replace-objects", "--literal-pathspecs",
             "ls-tree", "-z", "--full-tree", "HEAD", "--", *sorted(paths)],
            cwd=root, env={"PATH": os.defpath, "LC_ALL": "C", "GIT_CONFIG_NOSYSTEM": "1",
                           "GIT_CONFIG_GLOBAL": "/dev/null"},
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5, check=True,
        )
        if len(result.stdout) > 16384 or not result.stdout.endswith(b"\0"):
            return set()
        admitted = set()
        for item in result.stdout[:-1].split(b"\0"):
            matched = re.fullmatch(rb"(?:100644|100755) blob [0-9a-f]{40}\t([^\0]+)", item)
            if matched:
                name = matched[1].decode("ascii")
                if name in paths:
                    admitted.add(name)
        return admitted
    except (OSError, ValueError, subprocess.SubprocessError):
        return set()


class BackendDiagnosticEvidence:
    def __init__(self, tool):
        self.tool = tool
        self.tail = b""
        self.discard = False
        self.rows = []

    def feed(self, chunk):
        # Do not parse the bounded head/tail log splice. Accept only complete
        # streaming lines; never interpret a suffix of a discarded long line.
        if len(self.rows) >= BACKEND_CANDIDATE_LIMIT:
            return
        parts = chunk.split(b"\n")
        for i, part in enumerate(parts):
            if len(self.rows) >= BACKEND_CANDIDATE_LIMIT:
                self.tail = b""
                return
            final = i < len(parts) - 1
            if self.discard:
                if final:
                    self.discard = False
                continue
            line = self.tail + part
            self.tail = b""
            if len(line) > BACKEND_LINE_LIMIT:
                self.discard = not final
            elif final:
                self.accept(line)
            else:
                self.tail = line

    def accept(self, line):
        line = ANSI.sub(b"", line.rstrip(b"\r"))
        pattern = BACKEND_RUFF if self.tool == "ruff" else BACKEND_MYPY
        found = pattern.fullmatch(line)
        if not found:
            return
        try:
            row = dict(path=found["path"].decode("ascii"),
                       line=int(found["line"]),
                       column=int(found["column"]) if found["column"] is not None else None,
                       code=found["code"].decode("ascii"))
        except (ValueError, UnicodeError):
            return
        if backend_row_valid(row, self.tool) and row not in self.rows:
            self.rows.append(row)

    def project(self):
        admitted = tracked_backend_paths({row["path"] for row in self.rows})
        return [row for row in self.rows if row["path"] in admitted][:BACKEND_DIAGNOSTIC_LIMIT]


def backend_diagnostics_valid(rows, tool):
    if (type(rows) is not list or not 1 <= len(rows) <= BACKEND_DIAGNOSTIC_LIMIT
            or any(not backend_row_valid(row, tool) for row in rows)
            or any(row in rows[:i] for i, row in enumerate(rows))):
        return False
    paths = {row["path"] for row in rows}
    return tracked_backend_paths(paths) == paths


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
    tool = backend_tool(lane, step)
    backend = BackendDiagnosticEvidence(tool) if tool else None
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
                    if backend is not None:
                        try:
                            backend.feed(chunk)
                        except Exception:
                            # Supplemental evidence must never interrupt the real command.
                            backend = None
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
        diagnostics = backend.project() if backend is not None and status == "failure" and code else None
        row = record(step,status,code,category,truncated,*details(output),signal=first_visual,
                     diagnostics=diagnostics)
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
