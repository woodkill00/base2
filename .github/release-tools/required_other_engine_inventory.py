from collections import Counter
from pathlib import Path
import json
import re

SUITES = ("journeys", "volcano", "workspace-release")
ENGINES = ("chromium", "firefox", "webkit")
PROJECT = re.compile(r"^(chromium|firefox|webkit)(?:-[a-z0-9-]+)?$")

def list_cases(report):
    if report.get("errors"):
        raise ValueError("playwright-list-error")
    def walk(rows, parents=()):
        for suite in rows:
            titles = (*parents, suite["title"])
            for spec in suite.get("specs", []):
                for test in spec["tests"]:
                    project = test["projectName"]
                    m = PROJECT.fullmatch(project)
                    if not m:
                        raise ValueError("unknown-browser-project")
                    ident = (project, spec["file"], spec["line"], spec["column"], *titles, spec["title"])
                    yield m[1], ident
            yield from walk(suite.get("suites", []), titles)
    result = Counter(walk(report["suites"]))
    if not result or any(n != 1 for n in result.values()):
        raise ValueError("empty-or-duplicate-reference-case")
    return result

def verify_partition(baseline, partitions):
    combined = Counter()
    for engines, members in partitions:
        if any(engine not in engines for engine, _ in members):
            raise ValueError("test-was-sent-to-wrong-engine")
        combined.update(members)
    if combined != baseline:
        raise ValueError("partition-lost-added-or-duplicated-case")

EXACT = {
 ("journeys","firefox"):(40,"b2d4364e762e7f6235df96cbffe81a2818f7b5d8d8482178544b723c364908aa"),
 ("journeys","webkit"):(40,"ab58af841bdd2ffad78fb2b2fe33499b3b836840fe41cf81deb0bd9a860b64e7"),
 ("workspace","firefox"):(5,"7fd5d4f8bdd0a11374991c983dfb33047492441c36c0bf8e10379ee1b73e0fdd"),
 ("workspace","webkit"):(5,"a78782d2ed1d536ef2d24fa26567425e26a4a902778cb595d1fddb2e406a2e31"),
}

def verify_other(suite, report):
 import hashlib
 flat=list_cases(report)
 if any(key[0] not in {"firefox","webkit"} for key in flat):
  raise ValueError("unexpected-non-chromium-engine")
 for e in ("firefox","webkit"):
  keys=sorted(key for key in flat if key[0]==e)
  raw=json.dumps(keys,ensure_ascii=True,separators=(",",":")).encode()
  if (len(keys),hashlib.sha256(raw).hexdigest()) != EXACT[suite,e]:
   raise ValueError("non-chromium-inventory-mismatch")
 return len(flat)


def require_native_green(suite, report):
    verify_other(suite, report)
    def walks(rows):
        for row in rows:
            for spec in row.get("specs", []):
                yield from spec.get("tests", [])
            yield from walks(row.get("suites", []))
    for test in walks(report["suites"]):
        if test["expectedStatus"] != "passed" or test["status"] != "expected" or not test["results"]:
            raise ValueError("non-chromium-native-incomplete")
        if any(item["status"] != "passed" for item in test["results"]):
            raise ValueError("non-chromium-native-not-green")
