"""Offline, advisory-only recovery planning from normalized, reviewed CI evidence."""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

VERSION = 1
MAX_BYTES = 2_000_000
MAX_ROWS = 4096
TOK = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.:/-]{0,119}")
SHA = re.compile(r"[a-f0-9]{40}")
DIGEST = re.compile(r"[a-f0-9]{64}")
RUN = re.compile(r"[1-9][0-9]{0,19}")
TIME = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ")
KEY_FIELDS = ("workflow", "job", "check")
TARGET_FIELDS = ("repo", "head", "tree", "base")
OBS = ("queued", "running", "terminal")
OUTCOMES = (
    "passed", "test_failure", "reference_failure", "timeout", "setup_transient",
    "setup_failure", "canceled", "wrong_runner", "skipped",
)
ARTIFACT = ("available", "missing", "expired", "invalid")
RETRYABLE = {"wrong_runner", "setup_transient", "canceled"}
FIRST_FAILURE = set(OUTCOMES) - {"passed", "skipped"}
CODES = {
    "completed", "assertion", "webkit_navigation", "invalid_reference_set",
    "outer_timeout", "test_timeout", "known_transient_setup", "dependency_setup",
    "provenance_unavailable", "provider_canceled", "wrong_runner", "declared_skip",
    "not_executed", "interrupted",
}
CODE_FOR = {
    "passed": {"completed"}, "test_failure": {"assertion", "webkit_navigation"},
    "reference_failure": {"invalid_reference_set"}, "timeout": {"outer_timeout", "test_timeout"},
    "setup_transient": {"known_transient_setup"},
    "setup_failure": {"dependency_setup", "provenance_unavailable"},
    "canceled": {"provider_canceled", "interrupted"}, "wrong_runner": {"wrong_runner"},
    "skipped": {"declared_skip", "not_executed"},
}
LIFECYCLE = ("setup", "check-started", "check-finished")


class Invalid(ValueError):
    """Static error codes only; never echo untrusted input or raw logs."""


def need(predicate, code):
    if not predicate:
        raise Invalid(code)


def exact(obj, keys, code):
    need(isinstance(obj, dict) and obj.keys() == set(keys), code)


def rowlist(rows, code):
    need(isinstance(rows, list) and len(rows) <= MAX_ROWS, code)
    return rows


def token(value):
    need(isinstance(value, str) and TOK.fullmatch(value) is not None, "invalid-token")
    return value


def pattern(value, regex, code):
    need(isinstance(value, str) and regex.fullmatch(value) is not None, code)
    return value


def number(value, lo, hi, code):
    need(type(value) is int and lo <= value <= hi, code)
    return value


def timestamp(value):
    pattern(value, TIME, "invalid-time")
    try:
        return dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise Invalid("invalid-time") from None


def digest(obj):
    data = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(data.encode("ascii")).hexdigest()


def target(value):
    exact(value, TARGET_FIELDS, "invalid-target")
    need(re.fullmatch(r"[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+", token(value["repo"])),
         "invalid-repository")
    for field in ("head", "tree", "base"):
        pattern(value[field], SHA, "invalid-source-identity")
    return value


def key(value):
    return tuple(token(value[k]) for k in KEY_FIELDS)


def unique(rows, key_fn, conflict):
    found = {}
    for row in rows:
        k = key_fn(row)
        need(k not in found or found[k] == row, conflict)
        found[k] = row
    return found


def identity(item):
    return {field: item[field] for field in KEY_FIELDS}


def valid_evidence(obs, *, require_available=True):
    receipt = obs["receipt"]
    if receipt is None:
        return False
    fields = ("target", *KEY_FIELDS, "provider", "run", "attempt", "allocation",
              "runner", "outcome", "executed", "captures", "code", "artifactSha256")
    exact(receipt, fields, "invalid-receipt-shape")
    need(receipt["outcome"] in OUTCOMES, "unknown-outcome")
    need(type(receipt["executed"]) is bool, "invalid-execution-flag")
    number(receipt["captures"], 0, 10**6, "invalid-capture-count")
    need(receipt["code"] in CODES and receipt["code"] in CODE_FOR[receipt["outcome"]], "unknown-evidence-code")
    pattern(receipt["artifactSha256"], DIGEST, "invalid-artifact-digest")
    fields = ("target", *KEY_FIELDS, "provider", "run", "attempt", "allocation", "runner")
    return (all(receipt[k] == obs[k] for k in fields)
            and digest(receipt) == obs["receiptSha256"]
            and (not require_available or obs["artifact"] == "available"))


def attempt_class(obs, requirement):
    if obs["state"] != "terminal":
        return obs["state"]
    if not valid_evidence(obs):
        return "missing_evidence"
    receipt = obs["receipt"]
    result = receipt["outcome"]
    if obs["runner"] not in requirement["runners"]:
        return "wrong_runner" if result == "wrong_runner" and not receipt["executed"] else "unknown"
    if result in {"passed", "test_failure", "reference_failure", "timeout"}:
        if not receipt["executed"] or result == "passed" and receipt["captures"] < requirement["minCaptures"]:
            return "missing_evidence"
    elif result == "wrong_runner":
        return "unknown"
    return result


def plan(document):
    exact(document, ("version", "policy", "providerView", "observations", "claims", "progress"),
          "invalid-document")
    need(type(document["version"]) is int and document["version"] == VERSION, "unsupported-version")
    policy = document["policy"]
    exact(policy, ("target", "requirements"), "invalid-policy")
    selected = target(policy["target"])
    reqs = rowlist(policy["requirements"], "invalid-requirements")
    need(bool(reqs), "no-requirements")
    for r in reqs:
        exact(r, (*KEY_FIELDS, "owner", "required", "runners", "minCaptures",
                  "retryLimit", "dependsOn"), "invalid-requirement")
        key(r)
        if r["owner"] is not None:
            token(r["owner"])
        need(type(r["required"]) is bool, "invalid-required")
        runners = rowlist(r["runners"], "invalid-runners")
        need(0 < len(runners) <= 16, "invalid-runners")
        need(len({token(v) for v in runners}) == len(runners), "duplicate-runner")
        number(r["minCaptures"], 0, 10**6, "invalid-capture-count")
        number(r["retryLimit"], 0, 3, "invalid-retry-limit")
        for dep in rowlist(r["dependsOn"], "invalid-dependencies"):
            exact(dep, KEY_FIELDS, "invalid-dependency")
            key(dep)
    need(any(r["required"] for r in reqs), "no-required-checks")
    requirements = unique(reqs, key, "conflicting-requirement")
    for k, r in requirements.items():
        for dep in r["dependsOn"]:
            need(key(dep) in requirements and key(dep) != k, "unregistered-dependency")
    remaining = set(requirements)
    while remaining:
        leaves = {k for k in remaining if not any(key(d) in remaining for d in requirements[k]["dependsOn"])}
        need(bool(leaves), "cyclic-dependencies")
        remaining -= leaves

    view = document["providerView"]
    exact(view, ("target", "complete", "observedAt", "planAt"), "invalid-provider-view")
    view_target = target(view["target"])
    need(type(view["complete"]) is bool, "invalid-observation-completeness")
    seen, now = timestamp(view["observedAt"]), timestamp(view["planAt"])
    need(seen <= now, "future-provider-view")
    fresh = view["complete"] and view_target == selected and (now - seen).total_seconds() <= 300
    observations, unregistered, stale = {}, 0, 0
    fields = ("target", *KEY_FIELDS, "provider", "run", "attempt", "allocation", "runner",
              "startedAt", "observedAt", "state", "artifact", "receipt", "receiptSha256")
    raw_obs = rowlist(document["observations"], "invalid-observations")
    for obs in raw_obs:
        exact(obs, fields, "invalid-observation")
        obs_target = target(obs["target"])
        k = key(obs)
        for field in ("provider", "run", "allocation", "runner"):
            token(obs[field])
        pattern(obs["run"], RUN, "invalid-run-id")
        pattern(obs["allocation"], RUN, "invalid-allocation-id")
        need(obs["provider"] == "github-actions", "unregistered-provider")
        number(obs["attempt"], 1, 999, "invalid-attempt")
        need(timestamp(obs["startedAt"]) <= timestamp(obs["observedAt"]) <= seen, "invalid-observation-time")
        need(obs["state"] in OBS and obs["artifact"] in ARTIFACT, "unknown-observation-state")
        if obs["receiptSha256"] is not None:
            pattern(obs["receiptSha256"], DIGEST, "invalid-receipt-digest")
        if obs_target != selected:
            stale += 1
            continue
        if k not in requirements:
            unregistered += 1
            continue
        ident = (*k, obs["provider"], obs["run"], obs["attempt"], obs["allocation"])
        before = observations.get(ident)
        if before and before["observedAt"] == obs["observedAt"]:
            need(before == obs, "conflicting-allocation-observation")
        if before and before["state"] == "terminal" and obs["state"] == "terminal":
            need(before["receiptSha256"] == obs["receiptSha256"] and before["receipt"] == obs["receipt"],
                 "conflicting-terminal-evidence")
        if before and before["state"] == "terminal" and obs["state"] != "terminal":
            need(obs["observedAt"] <= before["observedAt"], "allocation-regressed")
        if before and obs["state"] == "terminal" and before["state"] != "terminal":
            need(before["observedAt"] <= obs["observedAt"], "allocation-regressed")
        if before is None or before["observedAt"] < obs["observedAt"]:
            observations[ident] = obs

    claims = {}
    for claim in rowlist(document["claims"], "invalid-claims"):
        exact(claim, ("target", *KEY_FIELDS, "slot", "intentId", "recordedAt", "run", "attempt"),
              "invalid-claim")
        ct = target(claim["target"])
        k = key(claim)
        slot = number(claim["slot"], 1, 3, "invalid-retry-slot")
        need(timestamp(claim["recordedAt"]) <= now, "future-claim")
        iid = pattern(claim["intentId"], DIGEST, "invalid-intent-id")
        need(iid == digest({"target": ct, "check": identity(claim), "slot": slot}), "claim-identity-mismatch")
        need((claim["run"] is None) == (claim["attempt"] is None), "incomplete-claim-binding")
        if claim["run"] is not None:
            pattern(claim["run"], RUN, "invalid-run-id")
            number(claim["attempt"], 1, 999, "invalid-attempt")
        if ct != selected:
            continue
        need(k in requirements, "unregistered-claim")
        old = claims.get((k, slot))
        need(old is None or old == claim, "conflicting-claim")
        claims[(k, slot)] = claim

    progress = {}
    rows = rowlist(document["progress"], "invalid-progress")
    for row in rows:
        exact(row, ("target", *KEY_FIELDS, "provider", "run", "attempt", "allocation",
                    "sequence", "phase", "observedAt"), "invalid-progress-event")
        pt = target(row["target"])
        k = key(row)
        for field in ("provider", "run", "allocation"):
            token(row[field])
        number(row["attempt"], 1, 999, "invalid-attempt")
        number(row["sequence"], 1, 10**6, "invalid-progress-sequence")
        need(row["phase"] in LIFECYCLE and timestamp(row["observedAt"]) <= seen, "invalid-progress-value")
        if pt == selected and k in requirements:
            ik = (*k, row["provider"], row["run"], row["attempt"], row["allocation"])
            obs = observations.get(ik)
            if obs is None:
                continue
            need(timestamp(obs["startedAt"]) <= timestamp(row["observedAt"]) <= timestamp(obs["observedAt"]),
                 "progress-outside-allocation")
            ek = (*ik, row["sequence"])
            need(ek not in progress or progress[ek] == row, "conflicting-progress-event")
            progress[ek] = row
    last_time = {}
    for ek, row in sorted(progress.items()):
        ik = ek[:-1]
        when = timestamp(row["observedAt"])
        need(ik not in last_time or when >= last_time[ik], "progress-time-regressed")
        last_time[ik] = when

    by_key = {k: [] for k in requirements}
    for ik, obs in observations.items():
        k = ik[:len(KEY_FIELDS)]
        by_key[k].append((obs, attempt_class(obs, requirements[k])))
    results = {}
    for k, r in sorted(requirements.items()):
        items = sorted(by_key[k], key=lambda pair: (
            pair[0]["startedAt"], pair[0]["run"], pair[0]["attempt"], pair[0]["allocation"]))
        failures = [o for o, c in items if c in FIRST_FAILURE or (
            o["state"] == "terminal" and valid_evidence(o, require_available=False)
            and o["receipt"]["outcome"] in FIRST_FAILURE)]
        latest = []
        if items:
            latest_run = max(items, key=lambda pair: int(pair[0]["run"]))[0]["run"]
            latest_attempt = max(o["attempt"] for o, _ in items if o["run"] == latest_run)
            latest = [(o, c) for o, c in items if o["run"] == latest_run and o["attempt"] == latest_attempt]
        classes = {c for _, c in latest}
        significant = classes - {"wrong_runner"} if classes - {"wrong_runner"} else classes
        state = next(iter(significant)) if len(significant) == 1 else "ambiguous" if significant else "unobserved"
        active = {c for _, c in items} & {"running", "queued"}
        if active:
            state = "running" if "running" in active else "queued"
        bindings = {(o["run"], o["attempt"]) for o, _ in latest}
        bound_claim_state = []
        for (ck, _), claim in sorted(claims.items()):
            if ck != k:
                continue
            if claim["run"] is None:
                bound_claim_state.append("waiting")
            elif (claim["run"], claim["attempt"]) in bindings:
                bound_claim_state.append("adopted")
            else:
                bound_claim_state.append("unreconciled")
        latest_ident = {(*k, o["provider"], o["run"], o["attempt"], o["allocation"]) for o, _ in latest}
        events = [row for ek, row in progress.items() if ek[:-1] in latest_ident]
        last = max(events, key=lambda e: (e["observedAt"], e["allocation"], e["sequence"]), default=None)
        if last:
            last = {k2: last[k2] for k2 in ("run", "attempt", "allocation", "sequence", "phase", "observedAt")}
        first = min(failures, key=lambda o: (o["observedAt"], int(o["allocation"])), default=None)
        results[k] = {
            **identity(r), "owner": r["owner"], "required": r["required"], "state": state,
            "observedAllocations": len(items),
            "allocations": [{
                **{f: o[f] for f in ("provider", "run", "attempt", "allocation", "runner",
                                     "startedAt", "observedAt", "artifact", "receiptSha256")},
                "disposition": classification,
                "artifactSha256": o["receipt"]["artifactSha256"] if (
                    o["receipt"] is not None and valid_evidence(o, require_available=False)) else None,
            } for o, classification in items],
            "retrySlotsRecorded": len(bound_claim_state),
            "claimStates": bound_claim_state,
            "firstFailure": None if first is None else ({
                f: first[f] for f in ("provider", "run", "attempt", "allocation", "observedAt", "receiptSha256")
            } | {"code": first["receipt"]["code"]}),
            "lastObservedProgress": last,
        }

    for k, entry in results.items():
        r, state = requirements[k], entry["state"]
        entry["next"] = "none"
        if r["owner"] is None:
            entry["next"] = "assign_owner"
        elif unregistered:
            entry["next"] = "resolve_unregistered_scope"
        elif not fresh:
            entry["next"] = "reconcile_provider"
        elif state in {"running", "queued"}:
            entry["next"] = "wait"
        elif {"waiting", "unreconciled"} & set(entry["claimStates"]):
            entry["next"] = "reconcile_claim"
        elif state in RETRYABLE:
            if any(results[key(d)]["state"] != "passed" for d in r["dependsOn"]):
                entry["next"] = "wait_for_dependencies"
            elif entry["retrySlotsRecorded"] >= r["retryLimit"]:
                entry["next"] = "retry_budget_exhausted"
            else:
                slot = next(s for s in range(1, r["retryLimit"] + 1) if (k, s) not in claims)
                entry["next"] = "recommend_targeted_retry"
                entry["recommendation"] = {
                    "target": selected, **identity(r), "slot": slot,
                    "intentId": digest({"target": selected, "check": identity(r), "slot": slot}),
                }
        elif state in {"timeout", "setup_failure", "test_failure", "reference_failure"}:
            entry["next"] = "diagnose_before_retest"
        elif (state == "skipped" and not r["required"]) or state == "passed":
            pass
        else:
            entry["next"] = "collect_or_reconcile_evidence"
    ready = (fresh and not unregistered and all(
        entry["state"] == "passed" and entry["next"] == "none"
        for entry in results.values() if entry["required"]))
    return {
        "version": VERSION, "mode": "advisory-only", "target": selected,
        "providerObservedAt": view["observedAt"], "providerViewFresh": fresh,
        "unregisteredObservations": unregistered, "staleObservations": stale,
        "allRequiredEvidenceObserved": ready, "checks": list(results.values()),
    }


def pairs(items):
    out = {}
    for k, v in items:
        need(k not in out, "duplicate-json-key")
        out[k] = v
    return out


def provenance(root, head, tree, source):
    """Refuse unknown history, exact-tree mismatch, or a review outside source ancestry."""
    for value in (head, tree, source):
        pattern(value, SHA, "invalid-source-identity")

    def git(*args):
        return subprocess.run(
            ["git", "-C", str(root), *args], capture_output=True,
            text=True, timeout=12, check=False,
        )

    actual = git("rev-parse", "--verify", f"{head}^{{tree}}")
    need(actual.returncode == 0 and actual.stdout.strip() == tree, "source-tree-unverified")
    actual_head = git("rev-parse", "--verify", "HEAD")
    need(actual_head.returncode == 0 and actual_head.stdout.strip() == head, "checkout-head-unverified")
    need(git("diff", "--quiet", "HEAD", "--").returncode == 0, "tracked-source-dirty")
    ancestor = git("merge-base", "--is-ancestor", source, head)
    need(ancestor.returncode == 0, "review-ancestry-unverified")
    return {"mode": "advisory-only", "provenance": "verified", "head": head, "tree": tree, "source": source}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument("input", nargs="?", type=Path)
    inputs.add_argument("--verify-provenance", nargs=4, metavar=("REPO", "HEAD", "TREE", "SOURCE"))
    args = parser.parse_args()
    try:
        if args.verify_provenance:
            print(json.dumps(provenance(*args.verify_provenance), sort_keys=True, separators=(",", ":")))
            return 0
        with args.input.open("rb") as stream:
            content = stream.read(MAX_BYTES + 1)
        need(len(content) <= MAX_BYTES, "input-too-large")
        doc = json.loads(content, object_pairs_hook=pairs, parse_constant=lambda _: need(False, "invalid-json"))
        print(json.dumps(plan(doc), sort_keys=True, separators=(",", ":")))
        return 0
    except Invalid as e:
        print(json.dumps({"mode": "advisory-only", "error": str(e)}), file=sys.stderr)
    except (OSError, ValueError, TypeError, RecursionError, subprocess.TimeoutExpired):
        print('{"mode":"advisory-only","error":"invalid-input"}', file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
