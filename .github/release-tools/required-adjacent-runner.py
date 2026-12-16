"""Closed adjacent browser coordinator; all launched programs are protected entry points."""
from __future__ import annotations
from contextlib import suppress
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys

from required_adjacent_suite_plan import ROUTES, new_attempt_clock, next_child_budget

ROOT = Path("/var/lib/base2-adjacent-tools/bin")
LAUNCHERS = {
    "chromium": ROOT / "required-adjacent-chromium-launcher",
    "firefox-webkit": ROOT / "required-adjacent-other-launcher",
}
SAFE_ENV = ("BASE2_REQUIRED_SOURCE_COMMIT", "BASE2_REQUIRED_SOURCE_TREE", "GITHUB_RUN_ID",
            "GITHUB_RUN_ATTEMPT", "GITHUB_ACTIONS", "GITHUB_WORKSPACE", "RUNNER_TEMP", "RUNNER_ENVIRONMENT",
            "ImageOS", "ImageVersion")
FULL_SHA = re.compile(r"[0-9a-f]{40}")

def child_environment(env, seconds):
    subset = {key: env[key] for key in SAFE_ENV if key in env}
    if not all(FULL_SHA.fullmatch(subset.get("BASE2_REQUIRED_SOURCE_"+s, "")) for s in ("COMMIT", "TREE")):
        raise ValueError("source-identity-missing")
    if subset.get("RUNNER_ENVIRONMENT") != "github-hosted" or subset.get("GITHUB_ACTIONS") != "true" or not all(
        re.fullmatch(r"[1-9][0-9]{0,19}", subset.get(k, "")) for k in ("GITHUB_RUN_ID","GITHUB_RUN_ATTEMPT")
    ):
        raise ValueError("run-identity-missing")
    subset.update(BASE2_REQUIRED_BUDGET_SECONDS=str(seconds), PATH="/usr/bin:/bin", LANG="C.UTF-8")
    return subset

def execute(suite, env, *, clock=new_attempt_clock, invoke, emit=print):
    started = clock()
    overall = 0
    timed_out = False
    for step in ROUTES[suite][1]:
        budget = next_child_budget(suite, step, started, clock())
        code = None
        if timed_out:
            reason = "not-run-after-lane-timeout"
        elif budget < 45:
            reason = "insufficient-time-after-cleanup-reserve"
        else:
            try:
                code = invoke(step, suite, budget, child_environment(env, budget))
            except (OSError, ValueError):
                code = 2
                reason = "lane-launch-or-identity-refused"
            else:
                reason = "passed" if code == 0 else ("lane-timeout" if code == 124 else "native-lane-rejected")
        timed_out = timed_out or code == 124
        emit("adjacent-required-lane " + json.dumps(
            {"suite":suite, "engine":step, "status":reason, "exit":code}, separators=(",", ":")))
        if overall == 0 and code != 0:
            overall = code if code is not None else 124
    return overall

def protected(path):
    import stat
    try:
        for part in (*reversed(path.parents), path):
            s=part.lstat()
            if s.st_uid != 0 or s.st_mode & 0o022:
                return False
            if part == path:
                return stat.S_ISREG(s.st_mode) and not s.st_mode & 0o6000 and os.access(part,os.X_OK)
            if not stat.S_ISDIR(s.st_mode):
                return False
    except OSError:
        return False
    return False

def run_child(step, suite, budget, env):
    path=LAUNCHERS[step]
    if not protected(path):
        raise OSError("launcher-unavailable-or-untrusted")
    # The child owns stronger local cleanup and must not leave detached workers.
    # Kill the child process group as a second bound; never start a new engine
    # after the caller's immutable deadline.
    with subprocess.Popen([str(path), "--require", suite], env=env, stdin=subprocess.DEVNULL,
                          start_new_session=True) as child:
        try:
            result=child.wait(timeout=budget)
        except subprocess.TimeoutExpired:
            with suppress(ProcessLookupError): os.killpg(child.pid,signal.SIGTERM)
            try: child.wait(timeout=4)
            except subprocess.TimeoutExpired:
                with suppress(ProcessLookupError): os.killpg(child.pid,signal.SIGKILL)
                child.wait()
            return 124
    return result if result >= 0 else 128-result

if __name__ == "__main__":
    if len(sys.argv)!=3 or sys.argv[1]!="--require" or sys.argv[2] not in ROUTES or os.geteuid()==0:
        raise SystemExit(2)
    raise SystemExit(execute(sys.argv[2],os.environ,invoke=run_child,emit=lambda line:print(line,flush=True)))
