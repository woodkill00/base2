"""Fixed Playwright Firefox/WebKit inventory and native test invocation."""
from __future__ import annotations
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import tempfile
from run_evidence import NativeEvidence
from required_other_engine_inventory import verify_other, require_native_green

APP = {
    "journeys": ("journeys", ("firefox","webkit")),
    "workspace": ("workspace-release", ("firefox-desktop","webkit-mobile")),
}
NODE = "/var/lib/base2-release-tools/node/bin/node"

def main(argv):
    if len(argv) != 2 or argv[1] not in APP or os.geteuid() == 0:
        return 2
    mode=argv[1]
    config,projects=APP[mode]
    workspace=Path(os.environ["GITHUB_WORKSPACE"]).resolve(strict=True)
    expected=[os.environ["BASE2_REQUIRED_SOURCE_COMMIT"],os.environ["BASE2_REQUIRED_SOURCE_TREE"]]
    if not all(re.fullmatch(r"[0-9a-f]{40}", x) for x in expected):
        return 2
    # No generic inherited endpoint may reach the Firefox/WebKit child.
    if "PW_TEST_CONNECT_WS_ENDPOINT" in os.environ:
        return 2
    limit=int(os.environ["BASE2_REQUIRED_BUDGET_SECONDS"])
    if not 45<=limit<=(360 if mode=="journeys" else 420):
        return 2
    def head():
        return subprocess.check_output(["/usr/bin/git","rev-parse","HEAD","HEAD^{tree}"],
                                       cwd=workspace,text=True,timeout=6).splitlines()
    started=time.monotonic()
    stage="source"
    try:
        if head()!=expected:
            raise ValueError
        args=[NODE,"node_modules/playwright/cli.js","test","--config=playwright."+config+".config.mjs",
              *("--project="+p for p in projects)]
        stage="test-list"
        listed=subprocess.run([*args,"--list","--reporter=json"],cwd=workspace/"react-app",timeout=20,
                              capture_output=True,check=False)
        if listed.returncode or len(listed.stdout)>1024*1024:
            raise ValueError
        count=verify_other(mode,json.loads(listed.stdout))
        print(f"adjacent-other suite={mode} stage=verified-inventory count={count}",flush=True)
        stage="native-test"
        remains=int(limit-(time.monotonic()-started))-8
        if remains<10:
            print(f"adjacent-other suite={mode} stage=native-test reason=not-run-budget",flush=True)
            return 124
        # Child test output is never copied to the public console. Classify
        # bounded data before close, without exporting URLs, values or titles.
        with tempfile.TemporaryDirectory(prefix="base2-other-report.") as temp, tempfile.TemporaryFile(mode="w+b") as log:
            report=Path(temp)/"result.json"
            evidence=NativeEvidence(workspace=mode=="workspace")
            def project(reason, exit_code):
                log.seek(0)
                raw=log.read(2*1024*1024+1)
                if len(raw)<=2*1024*1024:
                    evidence.feed(raw)
                evidence.publish(1,
                    124 if exit_code is None else (exit_code if exit_code>=0 else 128-exit_code),
                    reason,exit_code)
            try:
                run_env={**os.environ,"PLAYWRIGHT_JSON_OUTPUT_FILE":str(report)}
                cp=subprocess.run([*args,"--reporter=line,json"],cwd=workspace/"react-app",
                                  timeout=remains,check=False,env=run_env,
                                  stdout=log,stderr=subprocess.STDOUT)
            except subprocess.TimeoutExpired:
                project("native-timeout", None)
                raise
            if cp.returncode:
                project(None,cp.returncode)
            else:
                stage="native-inventory"
                if not report.is_file() or report.is_symlink() or report.stat().st_size>2*1024*1024:
                    raise ValueError
                require_native_green(mode,json.loads(report.read_bytes()))
        stage="source-after"
        if head()!=expected:
            raise ValueError
        return cp.returncode if cp.returncode >= 0 else 128-cp.returncode
    except subprocess.TimeoutExpired:
        print(f"adjacent-other suite={mode} stage={stage} reason=timeout",flush=True)
        return 124
    except (ValueError,OSError,KeyError):
        print(f"adjacent-other suite={mode} stage={stage} reason=refused",flush=True)
        return 2

if __name__=="__main__":
    raise SystemExit(main(sys.argv))
