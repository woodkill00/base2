"""Reject incomplete shared-preview reports without minting a release verdict."""
import argparse
import json
import os
import re
from pathlib import Path
import subprocess

PINS = {
    "react-app/playwright.workspace-release.config.mjs": "8f6a95bc591fd88e1adb64a0476672ca8b6ab7ef",
    "react-app/playwright.media-release.config.mjs": "0a9cc06211eea207cb0b36de5ae0763d70f69546",
    "react-app/e2e/workspace/workspace-release.spec.ts": "6aa6c0c41a4ac9708ebd5c35e1a0c679c12aaeae",
    "react-app/e2e/media/media-release.spec.ts": "f4e27b1b5560c1bc6dab9bea21021bd5d5a5e858"
}
CORE = set("""chromium-compact chromium-phone-dpr3 chromium-landscape-touch chromium-tablet
chromium-desktop chromium-ultrawide chromium-large-text chromium-400-zoom chromium-light
chromium-high-contrast""".split())
PROJECTS = {
    "workspace": CORE | {"firefox-desktop", "webkit-mobile"},
    "media": CORE | {"chromium-rtl", "chromium-reduced-motion"},
}
WORKSPACE_NARROW = {"chromium-compact", "chromium-large-text", "chromium-desktop"}
MEDIA_NARROW = {"chromium-desktop", "chromium-compact", "chromium-400-zoom",
                "chromium-light", "chromium-high-contrast", "chromium-rtl"}
TITLES = {
    "workspace": {
        "synthetic workspace fixture vocabulary is complete and explicit": None,
        "workspace records and schema are accessible, responsive, and visually stable": None,
        "workspace imports and exports are accessible, responsive, and visually stable": None,
        "selected record editing stays contained and saves or discards explicitly": WORKSPACE_NARROW,
        "workspace workflow confirmations cancel without mutation": WORKSPACE_NARROW,
    },
    "media": {
        "media detail preserves safe preview usage and consequence context": MEDIA_NARROW,
        "media picker is visually and keyboard contained in a real workflow": MEDIA_NARROW,
        "media library is accessible responsive and visually reviewed": None,
    },
}


def command(*argv):
    return subprocess.check_output(["git", *argv], text=True, stderr=subprocess.DEVNULL,
                                   timeout=10).strip()


def preflight():
    if command("rev-parse", "--is-shallow-repository") != "false":
        raise ValueError("incomplete-git-history")
    if not all(command("rev-parse", "HEAD:" + path) == sha for path, sha in PINS.items()):
        raise ValueError("workspace-or-media-contract-changed")


def expected(lane):
    return {(title, project): "passed" if scoped is None or project in scoped else "skipped"
            for title, scoped in TITLES[lane].items() for project in PROJECTS[lane]}


def validate(lane, report):
    planned = expected(lane)
    observed = {}
    if report["errors"] or report["stats"]["unexpected"] != 0 or report["stats"]["flaky"] != 0:
        raise ValueError("browser-reported-errors-or-flake")

    def collect(node):
        for spec in node.get("specs", []):
            if Path(spec["file"]).name != lane + "-release.spec.ts":
                raise ValueError("unexpected-spec")
            for item in spec["tests"]:
                key = (spec["title"], item["projectName"])
                statuses = [attempt["status"] for attempt in item["results"]]
                if key in observed or key not in planned or statuses != [planned[key]]:
                    raise ValueError("missing-duplicate-extra-or-unexpected-check")
                if statuses[0] == "passed" and item["results"][0]["workerIndex"] < 0:
                    raise ValueError("project-never-executed")
                if item["status"] != ("expected" if statuses[0] == "passed" else "skipped"):
                    raise ValueError("project-verdict-mismatch")
                observed[key] = statuses[0]
        for child in node.get("suites", []):
            collect(child)

    for suite in report["suites"]:
        collect(suite)
    if observed != planned:
        raise ValueError("incomplete-matrix")
    passes = list(observed.values()).count("passed")
    skips = len(observed) - passes
    if report["stats"]["expected"] != passes or report["stats"]["skipped"] != skips:
        raise ValueError("browser-totals-mismatch")
    return {"lane": lane, "executedPassed": passes, "declaredSkipped": skips}


def read_report(path):
    if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size <= 32 * 1024 * 1024:
        raise ValueError("missing-or-out-of-budget-browser-report")
    return json.loads(path.read_bytes())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    modes.add_parser("preflight")
    report = modes.add_parser("report")
    report.add_argument("workspace", type=Path)
    report.add_argument("media", type=Path)
    report.add_argument("profile", type=Path)
    args = parser.parse_args()
    try:
        preflight()
        if args.mode == "report":
            context = {"source": command("rev-parse", "HEAD"), "tree": command("rev-parse", "HEAD^{tree}"),
                       "run": int(os.environ["GITHUB_RUN_ID"]), "attempt": int(os.environ["GITHUB_RUN_ATTEMPT"])}
            profile = read_report(args.profile)
            artifact = profile["artifactSha256"]
            if (profile["build"]["binding"] != context
                    or profile["build"]["build"]["artifactDigest"] != artifact
                    or not re.fullmatch(r"sha256:[a-f0-9]{64}", artifact)
                    or profile["profile"] != {"site": "base2-obsidian", "layout": True, "volcano": True}):
                raise ValueError("shared-package-identity-mismatch")
            receipts = [validate(lane, read_report(getattr(args, lane))) for lane in PROJECTS]
            print(json.dumps({**context, "evidence": "advisory-not-a-release-verdict",
                              "artifactSha256": artifact, "checks": receipts}, sort_keys=True))
    except (ValueError, OSError, subprocess.SubprocessError, TypeError, KeyError, RecursionError):
        raise SystemExit("Shared preview evidence rejected; no release verdict was issued.") from None


if __name__ == "__main__":
    main()
