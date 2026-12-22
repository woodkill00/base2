"""Report reference drift and shared visual impact from exact Git objects, without builds."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import posixpath
import re
import subprocess
import sys
import tempfile
from collections import defaultdict

NATIVE_INPUTS = ("src","e2e","public","*.config.*","index.html","package*.json","../e2e/support","../scripts")
HEX = re.compile(r"[0-9a-f]{64}")
COMMIT = re.compile(r"[0-9a-f]{40}")
MAX_FILE = 32 * 1024 * 1024
MAX_BYTES = 256 * 1024 * 1024
MAX_INPUTS = 8192
MAX_REFERENCE = 512 * 1024
SCOPE = re.compile(r"[a-z0-9-]{1,100}")
LOCKED_GATE = "scripts/config/complete-gate-v1.json"
OPERATIONS_HC_PATH = ".github/visual-references/operations-chrome159"
OPERATIONS_HC_MANIFEST = re.compile(r"sequence-operations-cancel-env-([0-9a-f]{64})-chromium-high-contrast-linux\.json")
OPERATIONS_HC_IMAGES = ("sequence-operations-cancel-overview", "sequence-operations-cancel-000")
# Two eligible runner profiles. Static binding identities are not provider attestations.
OPERATIONS_HC_MIN_ENVIRONMENTS = 2
SUITE_PATHS = {
    "media": "react-app/e2e/media/media-release.spec.ts-snapshots",
    "workspace": "react-app/e2e/workspace/workspace-release.spec.ts-snapshots",
    "operations": "react-app/e2e/operations/operations-release.spec.ts-snapshots",
    "operations-hc-protected": OPERATIONS_HC_PATH,
    "volcano-layout": "react-app/e2e/layout/volcano-preservation.spec.ts-snapshots",
    "public-journeys": "react-app/e2e/journeys/public-journeys.spec.ts-snapshots",
}
SHARED_CONSUMERS = {"media", "operations", "workspace", "volcano-layout",
                    "public-journeys", "live-approved-volcano-home"}
CHECK_PLAN = {
    "media": {"requiredNative": ("media-library-visual-release",),
              "requiredContracts": ("media-library-contract", "media-library-plan")},
    "workspace": {"requiredNative": ("workspace-visual-release",),
                  "requiredContracts": ("workspace-visual-contract",)},
    "volcano-layout": {"requiredNative": ("feature-110-volcano",),
                       "requiredContracts": ("feature-110-reference",)},
    "public-journeys": {"requiredNative": ("feature-113-user-journeys",),
                        "requiredContracts": ()},
    "operations": {"requiredNative": (), "requiredContracts": ("operations-visual-contract",),
                   "separateNative": "operations visual matrix"},
    "live-approved-volcano-home": {"requiredNative": (), "requiredContracts": (),
                                  "separateNative": "separately authorized live preview"},
    "release-verdict": {"requiredNative": (), "requiredContracts": ("visual-baseline-contract",)}
}


def git(root, *args, **kwargs):
    return subprocess.check_output(["git","-C",str(root),*args],timeout=20,**kwargs)


def tracked_inputs(root: Path, commit: str):
    """Use the native pathspec verbatim against the candidate index, not mutable files."""
    with tempfile.TemporaryDirectory(prefix="base2-visual-index.") as t:
        env = {**os.environ,"GIT_INDEX_FILE":str(Path(t)/"index")}
        git(root,"read-tree",commit,env=env)
        raw = git(root/"react-app","ls-files","-z",*NATIVE_INPUTS,env=env)
    paths = sorted(p for p in raw.decode().split("\0") if p and "-snapshots/" not in p)
    if not 0 < len(paths) <= MAX_INPUTS or len(set(paths)) != len(paths):
        raise ValueError("visual-input-inventory-bounds")
    # Native files are ASCII paths; do not guess JS-vs-Python sorting otherwise.
    if any(not p.isascii() or re.search(r"[\n\r:]",p) or
           posixpath.normpath("react-app/"+p).startswith("../") for p in paths):
        raise ValueError("visual-input-path-not-canonical")
    return paths


class Blobs:
    def __init__(self, root):
        self.process = subprocess.Popen(["git","-C",str(root),"cat-file","--batch"],
                                        stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL)

    def read(self, ref: str, limit: int):
        assert self.process.stdin and self.process.stdout
        self.process.stdin.write(ref.encode("ascii")+b"\n")
        self.process.stdin.flush()
        header = self.process.stdout.readline(200).split()
        if len(header) != 3 or header[1] != b"blob":
            raise ValueError("visual-fingerprint-blob-unavailable")
        length = int(header[2])
        if not 0 <= length <= limit:
            raise ValueError("visual-fingerprint-blob-size")
        body = self.process.stdout.read(length)
        if len(body) != length or self.process.stdout.read(1) != b"\n":
            raise ValueError("visual-fingerprint-short-read")
        return body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        try:
            if self.process.stdin: self.process.stdin.close()
            if self.process.stdout: self.process.stdout.close()
            self.process.wait(timeout=4)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()


def dependency_hash(root: Path, commit: str, blobs: Blobs):
    paths = tracked_inputs(root,commit)
    all_names = []
    total = 0
    for relative in paths:
        path = posixpath.normpath("react-app/"+relative)
        raw = blobs.read(f"{commit}:{path}", min(MAX_FILE, MAX_BYTES-total))
        total += len(raw)
        all_names.append(relative+":"+hashlib.sha256(raw).hexdigest())
    return hashlib.sha256("\n".join(all_names).encode()).hexdigest(), len(paths)


def compatible_records(paths, blob, commit, deps):
    grouped = defaultdict(list)
    for p in paths:
        if not p.endswith(".json") or p.endswith(".review.json") or not p.split("/")[-1].startswith("sequence-"):
            continue
        if "-snapshots/" not in p or not p.isascii() or re.search(r"[\r\n]",p):
            continue
        row = json.loads(blob.read(f"{commit}:{p}",MAX_REFERENCE))
        if "binding" not in row:
            continue
        b = row["binding"]
        if not all(SCOPE.fullmatch(b[k]) for k in ("project","state")) or not HEX.fullmatch(b["dependencyHash"]):
            raise ValueError("visual-reference-binding-invalid")
        parent, _ = p.rsplit("/",1)
        key = (parent,b["project"],b["state"])
        grouped[key].append(b["dependencyHash"] == deps)
    return grouped


def protected_json(raw):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("visual-operations-protected-duplicate-key")
            result[key] = value
        return result
    return json.loads(raw, object_pairs_hook=unique)


def canonical_digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",",":"),
                                     ensure_ascii=False).encode()).hexdigest()


def protected_operations(root, paths, blob, commit, deps):
    """Inspect only checked-in Chrome159 reference bindings; never private run results."""
    profiles = {}
    for p in paths:
        parent, _, name = p.rpartition("/")
        if parent != OPERATIONS_HC_PATH or not name.endswith(".json") or name.endswith(".review.json"):
            continue
        if not name.startswith("sequence-operations-cancel"):
            continue
        match = OPERATIONS_HC_MANIFEST.fullmatch(name)
        if not match:
            raise ValueError("visual-operations-protected-reference-name")
        environment = match[1]
        raw = blob.read(f"{commit}:{p}", MAX_REFERENCE)
        manifest = protected_json(raw)
        binding = manifest["binding"]
        if (set(manifest) != {"schemaVersion","binding","images","review"}
                or set(binding) != {"project","test","route","state","target","routeStateHash","environmentHash",
                                   "fixtureVersion","dependencyHash","geometryVersion","pixelPolicy","schedule"}
                or manifest["schemaVersion"] != 1 or binding["project"] != "chromium-high-contrast"
                or binding["test"] != "operations center is accessible responsive and visually stable"
                or binding["route"] != "/operations" or binding["state"] != "operations-cancel"
                or binding["target"] != "dialog" or binding["environmentHash"] != environment
                or binding["fixtureVersion"] != "synthetic-v1" or not HEX.fullmatch(binding["dependencyHash"])
                or not HEX.fullmatch(binding["routeStateHash"]) or binding["geometryVersion"] != 1
                or binding["pixelPolicy"] != {"maxDiffPixelRatio": .02, "threshold": .2}
                or not isinstance(binding["schedule"], list) or len(binding["schedule"]) != 1):
            raise ValueError("visual-operations-protected-binding-invalid")
        images = manifest["images"]
        if [row["name"] for row in images] != [stem + ".png" for stem in OPERATIONS_HC_IMAGES]:
            raise ValueError("visual-operations-protected-image-inventory")
        for row, stem in zip(images, OPERATIONS_HC_IMAGES):
            image = blob.read(f"{commit}:{parent}/{stem}-chromium-high-contrast-linux.png", 28 * 1024 * 1024)
            if set(row) != {"name","sha256"} or not HEX.fullmatch(row["sha256"]) or hashlib.sha256(image).hexdigest() != row["sha256"]:
                raise ValueError("visual-operations-protected-image-digest")
        review_raw = blob.read(f"{commit}:{p[:-5]}.review.json", MAX_REFERENCE)
        review = protected_json(review_raw)
        ref = manifest["review"]
        if (set(ref) != {"sourceCommit","sourceTree","recordSha256"}
                or set(review) != {"schemaVersion","decision","sourceCommit","sourceTree","bindingSha256","imagesSha256","limitations"}
                or review["schemaVersion"] != 1 or review["decision"] != "approved-sequence"
                or review["sourceCommit"] != ref["sourceCommit"] or review["sourceTree"] != ref["sourceTree"]
                or not COMMIT.fullmatch(ref["sourceCommit"]) or not COMMIT.fullmatch(ref["sourceTree"])
                or review["bindingSha256"] != canonical_digest(binding)
                or review["imagesSha256"] != canonical_digest(images)
                or review["limitations"] != "captured neutral state only; unrelated overlays and states excluded"
                or hashlib.sha256(review_raw).hexdigest() != ref["recordSha256"]):
            raise ValueError("visual-operations-protected-review-binding")
        try:
            tree = git(root,"rev-parse",f'{ref["sourceCommit"]}^{{tree}}',text=True,
                       stderr=subprocess.DEVNULL).strip()
        except subprocess.SubprocessError as exc:
            raise ValueError("visual-operations-protected-history-unavailable") from exc
        if tree != ref["sourceTree"]:
            raise ValueError("visual-operations-protected-review-binding")
        try:
            git(root,"merge-base","--is-ancestor",ref["sourceCommit"],commit,stderr=subprocess.DEVNULL)
        except subprocess.CalledProcessError as exc:
            if exc.returncode != 1 or git(root,"rev-parse","--is-shallow-repository",text=True).strip() == "true":
                raise ValueError("visual-operations-protected-history-unavailable") from exc
            raise ValueError("visual-operations-protected-review-not-ancestor") from exc
        profiles[environment] = binding["dependencyHash"] == deps
    return {"scope": OPERATIONS_HC_PATH + "/chromium-high-contrast/operations-cancel",
            "environments": sorted(profiles), "currentEnvironments": sorted(k for k,v in profiles.items() if v),
            "requiredEnvironmentCount": OPERATIONS_HC_MIN_ENVIRONMENTS, "providerIdentity": "not-observed",
            "status": "observed"}


def protected_operations_report(root, paths, commit, deps):
    # Isolate the protected reference blob stream so malformed or oversized
    # evidence cannot poison other suites' independent source inventory.
    try:
        with Blobs(root) as blob:
            return protected_operations(root, paths, blob, commit, deps)
    except (OSError, subprocess.SubprocessError, KeyError, TypeError, ValueError) as exc:
        reason = str(exc)
        if not re.fullmatch(r"visual-[a-z-]{1,90}",reason):
            reason = "visual-operations-protected-invalid-reference"
        return {"scope": OPERATIONS_HC_PATH + "/chromium-high-contrast/operations-cancel",
                "environments": [], "currentEnvironments": [], "requiredEnvironmentCount": OPERATIONS_HC_MIN_ENVIRONMENTS,
                "providerIdentity": "not-observed", "status": "incomplete", "failure": reason}


def impacts(changed, fingerprint_changed=False):
    explicit = {lane for p in changed for lane in (
        ("media","workspace","operations","journeys","release-verdict") if p.startswith((
            "react-app/e2e/sequence-reference","react-app/e2e/continuous-scroll",
            "react-app/e2e/media-exact-snapshot-name","react-app/src/styles","e2e/support/")) else
        ("media","release-verdict") if p.startswith((
            "react-app/e2e/media/","react-app/playwright.media-release","scripts/python/media_",
            ".github/release-tools/",".github/actions/provision-media-native/")) else
        ("release-verdict",) if p.startswith((".github/workflows/","scripts/python/run_complete_gate")) else ()
    )}
    if fingerprint_changed:
        explicit.update(SHARED_CONSUMERS)
    return sorted(explicit)


def targeted_plan(lanes, gate_ids):
    result = {}
    for lane in lanes:
        if lane not in CHECK_PLAN:
            continue
        rule = CHECK_PLAN[lane]
        declared = tuple(rule.get("requiredNative",())) + tuple(rule.get("requiredContracts",()))
        result[lane] = dict(rule, missingGateInventory=[check for check in declared if check not in gate_ids],
                            observedVerdict="not-run")
    return result


def report(root, base, head):
    paths = git(root,"ls-tree","-r","--name-only","-z",head,"react-app/e2e","e2e",OPERATIONS_HC_PATH).decode().split("\0")
    prior_paths = git(root,"ls-tree","-r","--name-only","-z",base,"react-app/e2e","e2e",OPERATIONS_HC_PATH).decode().split("\0")
    changed = git(root,"diff","--name-only","-z",base,head).decode().split("\0")
    with Blobs(root) as blob:
        deps, files = dependency_hash(root,head,blob)
        prior_deps, _ = dependency_hash(root,base,blob)
        grouped = compatible_records(paths,blob,head,deps)
        old_grouped = compatible_records(prior_paths,blob,base,prior_deps)
        inventory = json.loads(blob.read(f"{head}:{LOCKED_GATE}",1024*1024))
        gate_ids = {check["id"] for check in inventory["checks"]}
    protected = protected_operations_report(root, paths, head, deps)
    prior_protected = protected_operations_report(root, prior_paths, base, prior_deps)
    protected["priorStatus"] = prior_protected["status"]
    if prior_protected["status"] == "incomplete":
        protected["priorFailure"] = prior_protected["failure"]
    protected["missingPriorEnvironments"] = (sorted(set(prior_protected["environments"]) - set(protected["environments"]))
                                            if protected["status"] == prior_protected["status"] == "observed" else [])
    stale = ["/".join(key) for key, profiles in sorted(grouped.items()) if not any(profiles)]
    by_suite = defaultdict(lambda: {"scopes":0,"stale":0,"newlyStale":0,"alreadyStale":0,"newScopesWithoutReference":0})
    for scope, profiles in grouped.items():
        suite = scope[0]
        by_suite[suite]["scopes"] += 1
        if not any(profiles):
            by_suite[suite]["stale"] += 1
            category = ("newScopesWithoutReference" if scope not in old_grouped else
                        "newlyStale" if any(old_grouped[scope]) else "alreadyStale")
            by_suite[suite][category] += 1
    missing_scopes = sorted(set(old_grouped) - set(grouped))
    for suite, _, _ in missing_scopes:
        by_suite[suite]["missingApprovedScopes"] = by_suite[suite].get("missingApprovedScopes", 0) + 1
    lanes = impacts(changed,deps != prior_deps)
    return dict(kind="visual-fix-preflight",base=base,head=head,dependencyHash=deps,
                inputs=files,priorDependencyHash=prior_deps,dependencyChanged=(deps != prior_deps),
                affectedLanes=lanes,checksToRequalify=targeted_plan(lanes,gate_ids),suites=dict(by_suite),
                protectedOperations=protected,staleScopes=stale,missingApprovedScopes=["/".join(key) for key in missing_scopes],
                lockedGateChanged=LOCKED_GATE in changed,
                runtime="not-observed",nativeVerdict="not-run")


def requested_blockers(receipt, requested):
    blockers = []
    requested = set(requested)
    if "operations" in requested:
        requested.add("operations-hc-protected")
    for suite in sorted(requested):
        if suite == "operations-hc-protected":
            info = receipt.get("protectedOperations", {})
            if info.get("status") == "incomplete" or info.get("priorStatus") == "incomplete":
                reason = info.get("failure") or info.get("priorFailure") or "visual-operations-protected-invalid-reference"
                detail = ("full review-source Git ancestry required; use verified complete history"
                          if reason == "visual-operations-protected-history-unavailable" else reason)
                blockers.append(f"{suite}: {detail}")
                continue
            missing = info.get("missingPriorEnvironments", [])
            total = len(info.get("environments", []))
            current = len(info.get("currentEnvironments", []))
            if missing:
                blockers.append(f"{suite}: {len(missing)} prior environment bindings are missing")
            if total < OPERATIONS_HC_MIN_ENVIRONMENTS:
                blockers.append(f"{suite}: missing or incomplete reference inventory")
            elif current < OPERATIONS_HC_MIN_ENVIRONMENTS:
                blockers.append(f"{suite}: only {current} of {total} environment bindings match the current source fingerprint")
            continue
        path = SUITE_PATHS[suite]
        info = receipt["suites"].get(path)
        if info and info.get("missingApprovedScopes", 0):
            blockers.append(f"{suite}: {info['missingApprovedScopes']} approved reference scopes are missing")
        elif not info or not info["scopes"] or (suite == "media" and info["scopes"] != 35):
            blockers.append(f"{suite}: missing or incomplete reference inventory")
        elif info["stale"]:
            blockers.append(f"{suite}: {info['stale']} of {info['scopes']} scopes have stale source fingerprints")
    return blockers


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root",type=Path,default=Path.cwd())
    parser.add_argument("--base",required=True)
    parser.add_argument("--head",required=True)
    parser.add_argument("--require-current-media",action="store_true")
    parser.add_argument("--require-suite",choices=sorted(SUITE_PATHS),action="append",default=[])
    args=parser.parse_args()
    try:
        if not COMMIT.fullmatch(args.base) or not COMMIT.fullmatch(args.head):
            raise ValueError("visual-preflight-requires-exact-commits")
        receipt=report(args.root,args.base,args.head)
    except (OSError, subprocess.SubprocessError, KeyError, TypeError, ValueError) as exc:
        safe = str(exc)
        reason = safe if re.fullmatch(r"visual-[a-z-]{1,90}",safe) else type(exc).__name__
        print(json.dumps(dict(kind="visual-fix-preflight", status="incomplete", failure=reason)))
        return 2
    selected = [*args.require_suite, *(["media"] if args.require_current_media else [])]
    blockers = requested_blockers(receipt,selected)
    if receipt["lockedGateChanged"]:
        blockers.insert(0, "required release gate inventory changed")
    receipt.update(status="blocked" if blockers else "ready-for-next-stage",
                   enforcedSuites=sorted(set(selected)), blockers=blockers)
    print(json.dumps(receipt,sort_keys=True,ensure_ascii=True),flush=True)
    for item in blockers:
        print(f"::error::Visual reference preflight blocked {item}; no build started.", file=sys.stderr)
    if blockers:
        return 2
    return 0

if __name__=="__main__":
    sys.exit(main())
