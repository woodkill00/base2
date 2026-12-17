"""Project bounded, source-bound browser failure categories without exporting raw logs."""
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys

from scripts.python.run_complete_gate import validate_gate_evidence
from visual_evidence_summary import binding_valid, classify, json_read, SCOPE
from run_evidence import NativeEvidence
from media_first_native_failure import project as first_media_failure, publish_before_artifact

CHECKS = ("feature-110-volcano", "feature-113-user-journeys",
          "media-library-visual-release", "workspace-visual-release")
MARKERS = {
    "invalid-reference-set": "invalid-reference-set",
    "missing-reference-set": "missing-reference-set",
    "pixel-mismatch": "pixel-mismatch",
    "runner-fingerprint-mismatch": "sequence-reference-environment-mismatch",
    "browser-launch": "browserType.launch",
    "provenance-ancestry": "merge-base --is-ancestor",
    "connection-refused": "ERR_CONNECTION_REFUSED",
    "test-timeout": "TimeoutError",
    "runtime-identity-unavailable": "runtime identity unavailable",
    "pixel-diff": "different pixels",
    "received-expected-assertion": "expect(received)",
}
HEX64 = re.compile(r"[0-9a-f]{64}")
LIMIT = 2 * 1024 * 1024
MEDIA = "media-library-visual-release"
MEDIA_ROOT = "e2e/media/media-release.spec.ts-snapshots/sequence-"
CASE = r"media-(?:detail-(?:deleted|pending|ready|restored)|library|picker)"
BROWSER = r"chromium-(?:400-zoom|compact|desktop|high-contrast|light|rtl|landscape-touch|phone-dpr3|tablet|ultrawide|large-text|reduced-motion)"
MEDIA_PATH = re.compile(re.escape(MEDIA_ROOT) + rf"({CASE})(?:-env-([a-f0-9]{{64}}))?-({BROWSER})-linux\.json")
CASE_HINT = re.compile(rf"Sequence ({CASE})(?: (?:overview|[0-9]{{3}}) needs an independently approved reference|: runtime identity unavailable; no candidate)")


def media_observation(row, reason):
    """Project only native receipt fields. Never infer the first throw from a later comparison."""
    match = MEDIA_PATH.fullmatch(row["referenceManifest"])
    binding = row.get("binding")
    if not match or row.get("schemaVersion") != 1 or not isinstance(binding, dict):
        raise ValueError("unknown media receipt")
    case, alternate, project = match.groups()
    runtime = binding.get("environmentHash")
    if (binding.get("project") != project or binding.get("state") != case
            or not isinstance(runtime, str) or not HEX64.fullmatch(runtime)
            or (alternate and alternate != runtime)):
        raise ValueError("inconsistent media identity")
    reference = row.get("referenceManifestSha256")
    if reference is not None and (not isinstance(reference, str) or not HEX64.fullmatch(reference)):
        raise ValueError("invalid manifest digest")
    error = row["manifestError"]
    if error == "missing-reference-set":
        if reference is not None:
            raise ValueError("inconsistent missing reference")
        stage, signal = "selection", "missing-reference-set"
    elif error == "invalid-reference-set":
        stage, signal = "reference", reason
    elif error is None:
        if reference is None:
            raise ValueError("comparison without reference")
        results = row["results"]
        if not isinstance(results, list) or not results:
            raise ValueError("missing comparison results")
        status = next((r["status"] for r in results if r["status"] != "matched"), None)
        if status is None and row.get("complete") is True:
            return None
        stage = "comparison"
        signal = {None: "comparison-incomplete", "mismatch": "snapshot-mismatch",
                  "comparison-error": "comparison-error", "invalid-reference": "image-digest",
                  "missing-reference": "missing-image"}[status]
    else:
        raise ValueError("unknown manifest outcome")
    return dict(project=project, caseId=case, environment=runtime,
                basis="none" if error == "missing-reference-set" else
                ("exact-environment" if alternate else "default"),
                reference=reference, stage=stage, signal=signal)


def media_binding_evidence(root, row, fields):
    """Keep replayable binding hashes and frame checksums, never images or raw UI data."""
    name = row.get("referenceManifest")
    match = MEDIA_PATH.fullmatch(name) if isinstance(name, str) else None
    binding = row.get("binding")
    error = row.get("manifestError")
    digest = row.get("referenceManifestSha256")
    results = row.get("results")
    if (not match or row.get("schemaVersion") != 1 or row.get("complete") is not True
            or not binding_valid(binding) or error not in (None, "invalid-reference-set")
            or not isinstance(digest, str) or not HEX64.fullmatch(digest)
            or not isinstance(results, list) or not 1 <= len(results) <= 64):
        return None
    state, alternate, project = match.groups()
    if (binding["state"] != state or binding["project"] != project
            or (alternate and alternate != binding["environmentHash"])):
        return None
    app = (root / "react-app").resolve()
    ref = app / name
    if ref.resolve() != ref:
        return None
    expected = json_read(verified_read(ref, digest, 512 * 1024))
    other = expected.get("binding")
    if not binding_valid(other):
        return None
    differences = sorted(key for key in binding if binding[key] != other[key])
    if error is not None and list(fields) != differences:
        return None
    statuses = {"matched", "mismatch", "comparison-error", "invalid-reference-set",
                "invalid-reference", "missing-reference", "missing-reference-set"}
    frames = []
    used = set()
    for frame in results:
        label = frame["label"]
        status = frame["status"]
        checksum = frame["actual"]["sha256"]
        if (not isinstance(label, str) or not re.fullmatch(r"overview|[0-9]{3}", label)
                or label in used or status not in statuses
                or not isinstance(checksum, str) or not HEX64.fullmatch(checksum)):
            return None
        used.add(label)
        frames.append({"label": label, "status": status, "actualSha256": checksum})
    def sha(value):
        content = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
        return hashlib.sha256(content.encode("ascii")).hexdigest()
    return {
        "caseId": state, "project": project, "reference": name, "referenceManifestSha256": digest,
        "environmentHash": binding["environmentHash"], "dependencyHash": binding["dependencyHash"],
        "actualBindingSha256": sha(binding), "scheduleSha256": sha(binding["schedule"]),
        "differingFields": differences, "frames": frames,
    }


def media_summary(report):
    for check in report["checks"]:
        if "mediaEvidence" not in check:
            continue
        evidence = check["mediaEvidence"]
        parts = [MEDIA, f"exit={check['exitCode']}"]
        for key, count in check.get("markers", {}).items():
            parts.append(f"{key}={count}")
        if evidence["observations"]:
            # Scan order is not execution order.
            parts.append("receipt-example")
            parts.extend(f"{k}={v or 'unavailable'}" for k, v in evidence["observations"][0].items())
        else:
            parts.append("reference=unavailable")
        parts.extend(f"{k}={v}" for k, v in evidence.items() if k not in {"observations", "referenceBindings", "firstNativeFailure"})
        return " ".join(parts)
    return ""


def marker_counts(data):
    return {name: data.count(tag.encode()) for name, tag in MARKERS.items()
            if tag.encode() in data}


def verified_read(path, sha, limit):
    if path.is_symlink():
        raise ValueError("unexpected link")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit or (sha and hashlib.sha256(data).hexdigest() != sha):
        raise ValueError("file exceeds budget or differs from receipt")
    return data


def binding_details(root, source, tree, run, attempt, media):
    counts = Counter()
    mismatches = {}
    visited = 0
    for out in (root / ".artifacts", root / "react-app" / "test-results", root / "test-results"):
        if not out.is_dir() or out.is_symlink():
            continue
        for dirname, dirs, files in os.walk(out, followlinks=False):
            dirs[:] = sorted(d for d in dirs if not d.startswith("."))
            visited += len(dirs) + len(files)
            if visited > 30_000:
                return dict(counts), list(mismatches.values()), True
            for basename in sorted(files):
                if not re.fullmatch(r"sequence-[a-z0-9-]{1,180}\.json", basename):
                    continue
                try:
                    row = json_read(verified_read(Path(dirname) / basename, None, 512 * 1024))
                    if not isinstance(row, dict) or row.get("kind") != "sequence-comparison":
                        continue
                    if tuple(row.get(k) for k in ("sourceCommit","sourceTree","runId","attempt")) != (source,tree,run,attempt):
                        continue
                    path, reason, fields = classify(root, row)
                    counts[reason] += 1
                    if isinstance(path, str) and path.startswith("e2e/media/"):
                        try:
                            observation = media_observation(row, reason)
                        except (KeyError, ValueError, AttributeError, TypeError):
                            media["invalidReceipts"] += 1
                            continue
                        try:
                            evidence = media_binding_evidence(root, row, fields)
                        except (KeyError, ValueError, AttributeError, TypeError, OSError, RecursionError):
                            evidence = None
                        if evidence is not None:
                            if len(media["referenceBindings"]) < 64:
                                media["referenceBindings"].append(evidence)
                            else:
                                media["referenceBindingsTruncated"] = True
                        else:
                            media["referenceBindingsUnavailable"] += 1
                        if observation:
                            if len(media["observations"]) < 64:
                                media["observations"].append(observation)
                            else:
                                media["receiptTruncated"] = True
                    if not isinstance(path, str) or not SCOPE.fullmatch(path) or reason == "no-reference-error":
                        continue
                    item = {"scope": path, "reason": reason, "differingFields": fields}
                    for field in ("dependencyHash", "environmentHash"):
                        value = (row.get("binding") or {}).get(field)
                        if isinstance(value, str) and HEX64.fullmatch(value):
                            item[field] = value
                    key = json.dumps(item, sort_keys=True)
                    if len(mismatches) < 240 or key in mismatches:
                        mismatches[key] = item
                except (OSError, ValueError, TypeError, AttributeError, RecursionError):
                    counts["receipt-unreadable"] += 1
    return dict(counts), list(mismatches.values()), False


# Only the first attempt's dispatcher envelope is observed here. The dispatcher
# reports a wrapper exit, not a separately attested browser child status.
FIRST_GATE_ATTEMPT = re.compile(rb"^=== attempt 1 (?:exit (-?[0-9]{1,3})|(timeout) after [0-9]+ seconds|(process launch failed)) ===$")
LATER_GATE_ATTEMPT = re.compile(rb"^=== attempt (?:[2-9]|[1-9][0-9]+) ")

def adjacent_first_attempt(raw, check, *, source, tree, run, attempt):
    if check not in CHECKS or check == MEDIA:
        raise ValueError("unsupported adjacent check")
    row = dict(check=check, sourceCommit=source, sourceTree=tree, runId=run,
               runAttempt=attempt, checkAttempt=1, wrapperExit=None, case=None,
               cause="first-native-cause-unavailable")
    if not isinstance(raw, bytes) or not 0 < len(raw) <= LIMIT:
        return row
    lines = iter(raw.splitlines())
    first = FIRST_GATE_ATTEMPT.fullmatch(next(lines, b""))
    if not first:
        return row
    code, timed, launch = first.groups()
    if code is not None:
        row["wrapperExit"] = int(code)
        if row["wrapperExit"] == 0:
            return row
    if timed or launch:
        row["cause"] = "dispatcher-timeout" if timed else "dispatcher-launch-failed"
        return row
    suites = {"feature-110-volcano":"volcano", "feature-113-user-journeys":"journeys",
              "workspace-visual-release":"workspace"}
    trusted_causes = {"native-result-missing","native-case-skipped","native-timeout","sequence-binding",
                      "browser-launch","fixture-connection-refused","still-image-assertion",
                      "native-assertion","native-cause-unavailable","native-case-interrupted",
                      "native-global-error"}
    protected_observed = None
    classifier = NativeEvidence(workspace=check == "workspace-visual-release")
    for line in lines:
        if LATER_GATE_ATTEMPT.match(line):
            break
        if protected_observed is None and len(line)<=2048 and line.startswith(b'{"lane":"required-adjacent-chromium",'):
            try:
                record = json.loads(line)
                value = record.get("value")
                if (set(record)=={"lane","suite","key","value"} and record["suite"]==suites[check]
                    and record["key"]=="first-native-failure" and isinstance(value,dict)
                    and set(value)=={"caseId","project","cause"}
                    and ((value["caseId"] is None and value["project"] is None)
                         or (re.fullmatch(r"[a-f0-9]{20}-[a-f0-9]{20}",value["caseId"])
                             and re.fullmatch(r"chromium(?:-[a-z0-9-]{1,40})?",value["project"])))
                    and value["cause"] in trusted_causes):
                    protected_observed = value
            except (ValueError,TypeError):
                pass
        classifier.feed(line[:8192] + b"\n")
    if protected_observed is not None:
        if protected_observed["caseId"] is not None:
            row["case"] = {"id":protected_observed["caseId"],"browser":protected_observed["project"]}
        row["cause"] = protected_observed["cause"]
        return row
    row["case"] = classifier.case
    if classifier.cause:
        row["cause"] = classifier.cause
    return row

def retain_adjacent_child_failure(row, root, *, run, attempt):
    """Fallback for an incomplete reporter: classify the true native child log."""
    if row.get("case") is not None or row.get("cause") != "first-native-cause-unavailable":
        return row
    if (str(row.get("runId")) != str(run) or str(row.get("runAttempt")) != str(attempt)
            or not re.fullmatch(r"[1-9][0-9]{0,19}", str(run))
            or not re.fullmatch(r"[1-9][0-9]{0,5}", str(attempt))):
        return row
    suite = {"workspace-visual-release": "workspace", "feature-110-volcano": "volcano",
             "feature-113-user-journeys": "journeys"}.get(row.get("check"))
    if not suite:
        return row
    parts = (".artifacts", "adjacent-required-chromium", f"{run}-{attempt}", suite)
    try:
        fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            for part in parts:
                new = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                os.close(fd)
                fd = new
            child = os.open("native.private.log", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
            with os.fdopen(child, "rb") as stream:
                meta = os.fstat(stream.fileno())
                if (not stat.S_ISREG(meta.st_mode) or meta.st_uid != os.geteuid()
                        or meta.st_mode & 0o077 or meta.st_size > LIMIT):
                    return {**row, "childEvidence": "unsafe-or-over-budget"}
                raw = stream.read(LIMIT + 1)
        finally:
            os.close(fd)
    except OSError:
        return {**row, "childEvidence": "unavailable"}
    if not raw or len(raw)>LIMIT:
        return {**row, "childEvidence": "empty-or-over-budget"}
    parsed = NativeEvidence(workspace=suite == "workspace")
    for line in raw.splitlines():
        parsed.feed(line[:8192] + b"\n")
    return {**row, "case": parsed.case, "cause": parsed.cause or row["cause"],
            "childEvidence": "source-bound-native-log"}


def project(root, directory):
    summary_raw = verified_read(directory / "gate-summary.json", None, LIMIT)
    summary = json_read(summary_raw)
    source, tree, run, attempt = (summary[k] for k in
        ("headCommit","sourceTree","githubRunId","githubRunAttempt"))
    head_ref = lambda ref: subprocess.check_output(
        ["git","rev-parse",ref], cwd=root, text=True, timeout=10).strip()
    if (source, tree, run, attempt) != (
        head_ref("HEAD"), head_ref("HEAD^{tree}"),
        os.environ["GITHUB_RUN_ID"], int(os.environ["GITHUB_RUN_ATTEMPT"])):
        raise ValueError("gate summary identity mismatched")
    private_path, = sorted(root.glob(".artifacts/complete-gate/*/result.json"))
    private = validate_gate_evidence(private_path, root)
    if private["sourceCommit"] != source:
        raise ValueError("private evidence source mismatched")
    indexed = {x["id"]: x for x in private["checks"]}
    public = {x["id"]: x for x in summary["checks"]}
    media = dict(observations=[], invalidReceipts=0, receiptTruncated=False,
                 firstRejectionUnavailable=True, logCaseHints=[], referenceBindings=[],
                 referenceBindingsTruncated=False, referenceBindingsUnavailable=0)
    checks = []
    for key in CHECKS:
        old, published = indexed[key], public[key]
        if any(old[field] != published[field] for field in ("status","exitCode","attempts","startedAt","finishedAt")):
            raise ValueError("private and public result disagreed")
        line = {k: old[k] for k in ("id","status","exitCode","attempts")}
        if old["status"] == "failed" and old.get("artifact") == key + ".log":
            line["logSha256"] = old["artifactSha256"]
            line["logSize"] = old["artifactSize"]
            if old["artifactSize"] <= LIMIT:
                raw = verified_read(
                    private_path.parent / old["artifact"], old["artifactSha256"], LIMIT)
                line["markers"] = marker_counts(raw)
                if key == MEDIA:
                    media["firstNativeFailure"] = first_media_failure(
                        raw, source=source, tree=tree, run=run, attempt=attempt)
                    media["logCaseHints"] = sorted(set(CASE_HINT.findall(raw.decode("utf8", "replace"))))
                    pixels = re.findall(rb"\b[0-9]+ pixels \(ratio [0-9.]+ of all image pixels\) are different", raw)
                    if pixels:
                        line["markers"]["pixel-difference"] = len(pixels)
            else:
                line["observation"] = "log-over-budget"
            if key != MEDIA:
                line["firstObservedFailure"] = adjacent_first_attempt(
                    raw if old["artifactSize"] <= LIMIT else None, key,
                    source=source, tree=tree, run=run, attempt=attempt)
        if key != MEDIA and old["status"] == "failed" and "firstObservedFailure" not in line:
            line["firstObservedFailure"] = adjacent_first_attempt(
                None, key, source=source, tree=tree, run=run, attempt=attempt)
        if key != MEDIA and "firstObservedFailure" in line:
            line["firstObservedFailure"] = retain_adjacent_child_failure(
                line["firstObservedFailure"], root, run=run, attempt=attempt)
        checks.append(line)
    counts, mismatches, truncated = binding_details(root, source, tree, run, str(attempt), media)
    media["referenceBindings"].sort(key=lambda r: (r["project"], r["caseId"], r["reference"]))
    media["referenceBindingsTruncated"] |= truncated
    for line in checks:
        if line["id"] == MEDIA and line["status"] == "failed":
            media["observations"].sort(key=lambda r: (r["project"], r["caseId"], r["signal"]))
            media["receiptTruncated"] |= truncated
            media["logOverBudget"] = line.get("observation") == "log-over-budget"
            media["logUnavailable"] = "markers" not in line
            media["failureReceiptUnavailable"] = not media["observations"]
            if "firstNativeFailure" not in media:
                media["firstNativeFailure"] = first_media_failure(
                    None, source=source, tree=tree, run=run, attempt=attempt)
            line["mediaEvidence"] = media
    return {"schemaVersion": 1, "headCommit": source, "sourceTree": tree,
            "githubRunId": run, "githubRunAttempt": attempt,
            "gateSummarySha256": hashlib.sha256(summary_raw).hexdigest(),
            "checks": checks, "receiptCounts": counts, "receiptScanTruncated": truncated,
            "refusals": mismatches, "mediaReferenceEvidence": {
                "bindings": media["referenceBindings"],
                "truncated": media["referenceBindingsTruncated"],
                "unavailable": media["referenceBindingsUnavailable"],
            }}


def main():
    directory = Path(os.environ["RUNNER_TEMP"]) / "complete-gate-evidence"
    try:
        report = project(Path.cwd(), directory)
        # Record safe identity even if creating or uploading the optional JSON fails.
        for entry in report["mediaReferenceEvidence"]["bindings"]:
            head = {key: value for key, value in entry.items() if key != "frames"}
            print("media-reference-binding " + json.dumps(head, sort_keys=True, ensure_ascii=True), flush=True)
        first_failure = next((row.get("mediaEvidence", {}).get("firstNativeFailure")
                              for row in report["checks"] if row["id"] == MEDIA), None)
        for entry in report["checks"]:
            if failure := entry.get("firstObservedFailure"):
                print("adjacent-first-failure " + json.dumps(failure, sort_keys=True, ensure_ascii=True), flush=True)
        def persist():
            with (directory / "visual-failure-detail.json").open("x", encoding="utf-8") as stream:
                json.dump(report, stream, indent=2, ensure_ascii=True)
        publish_before_artifact(first_failure, persist)
        text = media_summary(report)
        if text:
            print(text)
            if os.environ.get("GITHUB_STEP_SUMMARY"):
                try:
                    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as stream:
                        stream.write("\n### Media failure evidence\n\n" + text + "\n")
                except OSError:
                    # Keep the verified JSON available for the existing upload step.
                    print("Media Markdown summary unavailable", file=sys.stderr)
    except (KeyError, ValueError, OSError, subprocess.SubprocessError):
        sys.exit("Could not verify the gate's visual failure evidence.")


if __name__ == "__main__":
    main()
