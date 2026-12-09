"""Plan one exact artifact-reusing retry from reviewed provider-neutral evidence.

This module never launches a job, writes a ledger, or changes a CI verdict.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
import json
from pathlib import Path
import sys

from ci_recovery_shadow import (
    DIGEST, KEY_FIELDS, MAX_BYTES, Invalid, digest, exact, key, need, number,
    pattern, target, timestamp, token,
)

TRANSIENT_RUNNER_CODES = frozenset({
    "runner_boot_unavailable", "runner_evicted", "runner_lost",
})
NO_RETRY_CODES = frozenset({
    "test_failure", "reference_failure", "test_timeout", "setup_failure",
    "provider_cancelled", "wrong_runner", "missing_evidence",
})
STATE = frozenset({"queued", "running", "terminal"})
MAX_VIEW_AGE = 300
LOAD_MARGIN = 300


def sha(value):
    return pattern(value, DIGEST, "invalid-digest")


def check(value):
    exact(value, KEY_FIELDS, "invalid-check")
    key(value)
    return value


def code(value, allowed, error):
    token(value)
    need(value in allowed, error)
    return value


def failure(value):
    exact(value, ("target", "check", "provider", "run", "attempt", "allocation",
                  "code", "evidenceKind", "testStarted", "observedAt", "buildManifestSha256",
                  "receiptSha256"), "invalid-first-failure")
    target(value["target"])
    check(value["check"])
    for field in ("provider", "run", "allocation"):
        token(value[field])
    number(value["attempt"], 1, 999, "invalid-attempt")
    code(value["code"], TRANSIENT_RUNNER_CODES | NO_RETRY_CODES, "invalid-failure-code")
    code(value["evidenceKind"], {"provider_runner_event", "check_result", "unknown"}, "invalid-evidence-kind")
    need(type(value["testStarted"]) is bool, "invalid-test-started")
    timestamp(value["observedAt"])
    sha(value["buildManifestSha256"])
    sha(value["receiptSha256"])
    raw = {field: val for field, val in value.items() if field != "receiptSha256"}
    need(value["receiptSha256"] == digest(raw), "first-failure-receipt-mismatch")
    return value


def build(value):
    exact(value, ("manifest", "manifestSha256", "receipt"), "invalid-build")
    m = value["manifest"]
    exact(m, ("target", "provider", "buildKey", "run", "attempt", "allocation",
              "inputSha256", "artifactId", "artifactSha256", "sizeBytes", "createdAt",
              "expiresAt"), "invalid-build-manifest")
    target(m["target"])
    for field in ("provider", "buildKey", "run", "allocation", "artifactId"):
        token(m[field])
    number(m["attempt"], 1, 999, "invalid-build-attempt")
    number(m["sizeBytes"], 1, 1 << 50, "invalid-build-size")
    sha(m["inputSha256"])
    sha(m["artifactSha256"])
    need(timestamp(m["createdAt"]) < timestamp(m["expiresAt"]), "invalid-build-duration")
    need(sha(value["manifestSha256"]) == digest(m), "build-manifest-hash-mismatch")

    r = value["receipt"]
    exact(r, ("provider", "artifactId", "manifestSha256", "artifactSha256", "sizeBytes",
              "verifiedAt", "availability", "run", "attempt", "allocation",
              "producerConclusion", "producerReceiptSha256", "receiptSha256"), "invalid-build-receipt")
    token(r["provider"])
    token(r["artifactId"])
    token(r["run"])
    token(r["allocation"])
    number(r["attempt"], 1, 999, "invalid-producer-attempt")
    code(r["producerConclusion"], {"success", "failure", "unknown"}, "invalid-producer-result")
    sha(r["producerReceiptSha256"])
    need(sha(r["receiptSha256"]) == digest({key: val for key, val in r.items() if key != "receiptSha256"}),
         "build-verification-receipt-hash-mismatch")
    sha(r["manifestSha256"])
    sha(r["artifactSha256"])
    number(r["sizeBytes"], 1, 1 << 50, "invalid-build-size")
    timestamp(r["verifiedAt"])
    code(r["availability"], {"verified", "unavailable"}, "invalid-build-availability")
    return value


def plan(doc):
    exact(doc, ("version", "target", "check", "policy", "view", "firstFailure",
                "build", "claim"), "invalid-action-document")
    need(type(doc["version"]) is int and doc["version"] == 1, "unsupported-version")
    selected, scoped = target(doc["target"]), check(doc["check"])
    p, v, f, b, claim = (doc[k] for k in ("policy", "view", "firstFailure", "build", "claim"))
    exact(p, ("provider", "buildKey", "inputSha256", "minimumReuseSeconds",
              "retryEnabled", "actionScope"), "invalid-action-policy")
    token(p["provider"])
    token(p["buildKey"])
    sha(p["inputSha256"])
    number(p["minimumReuseSeconds"], 60, 7200, "invalid-reuse-window")
    need(type(p["retryEnabled"]) is bool, "invalid-retry-enabled")
    code(p["actionScope"], {"single_check", "unsupported"}, "invalid-action-scope")
    exact(v, ("target", "check", "provider", "complete", "observedAt", "planAt",
              "latestRun", "latestAttempt", "latestAllocation", "state", "outcome",
              "receiptSha256", "firstFailedReceiptSha256", "claimLedgerComplete", "action"), "invalid-action-view")
    target(v["target"])
    check(v["check"])
    v_provider = token(v["provider"])
    for field in ("latestRun", "latestAllocation"):
        token(v[field])
    number(v["latestAttempt"], 1, 999, "invalid-latest-attempt")
    need(type(v["complete"]) is bool, "invalid-observation-completeness")
    need(type(v["claimLedgerComplete"]) is bool, "invalid-claim-ledger-status")
    state = code(v["state"], STATE, "invalid-observation-state")
    if state == "terminal":
        code(v["outcome"], TRANSIENT_RUNNER_CODES | NO_RETRY_CODES | {"passed"}, "invalid-observation-outcome")
        sha(v["receiptSha256"])
    else:
        need(v["outcome"] is None and v["receiptSha256"] is None, "nonterminal-receipt")
    sha(v["firstFailedReceiptSha256"])
    action = v["action"]
    if action is not None:
        exact(action, ("intentScope", "affectedChecks", "verifiedAt", "receiptSha256"), "invalid-observed-action")
        code(action["intentScope"], {"single_check", "unsupported"}, "invalid-observed-action-scope")
        need(isinstance(action["affectedChecks"], list) and len(action["affectedChecks"]) <= 64,
             "invalid-action-closure")
        for affected in action["affectedChecks"]:
            check(affected)
        timestamp(action["verifiedAt"])
        sha(action["receiptSha256"])
        view_action = {"target": v["target"], "check": v["check"], "provider": v["provider"],
                       "run": v["latestRun"], "attempt": v["latestAttempt"], "allocation": v["latestAllocation"],
                       **{field: val for field, val in action.items() if field != "receiptSha256"}}
        need(action["receiptSha256"] == digest(view_action), "action-closure-receipt-mismatch")
    observed, now = timestamp(v["observedAt"]), timestamp(v["planAt"])
    need(observed <= now, "future-provider-view")
    failure(f)
    need(timestamp(f["observedAt"]) <= observed, "first-failure-after-provider-view")
    # The idempotency key stays stable even if somebody replaces an artifact,
    # changes provider, retries under a different run ID, or edits policy.
    intent_id = digest({"target": selected, "check": scoped, "slot": 1})
    if claim is not None:
        exact(claim, ("intentId", "state", "recordedAt"), "invalid-retry-claim")
        need(sha(claim["intentId"]) == intent_id, "claim-binding-mismatch")
        code(claim["state"], {"reserved", "ambiguous", "dispatched", "consumed"}, "invalid-claim-state")
        need(timestamp(claim["recordedAt"]) <= now, "future-claim")
        need(timestamp(claim["recordedAt"]) >= timestamp(f["observedAt"]), "claim-before-first-failure")

    result = {
        "version": 1,
        "mode": "offline-plan-only",
        "target": deepcopy(selected),
        "check": deepcopy(scoped),
        "requiredVerdictChanged": False,
        "firstFailure": None,
    }
    def same_scope(row):
        return row["target"] == selected and row["check"] == scoped and row["provider"] == p["provider"]

    if same_scope(f):
        result["firstFailure"] = deepcopy(f)

    def stop(reason):
        return {**result, "next": reason, "retryIntent": None}

    if not v["complete"] or not same_scope(v) or (now - observed).total_seconds() > MAX_VIEW_AGE:
        return stop("refresh_exact_provider_evidence")
    if result["firstFailure"] is None or v["firstFailedReceiptSha256"] != f["receiptSha256"]:
        return stop("preserve_exact_first_failure")
    if not v["claimLedgerComplete"]:
        return stop("reconcile_retry_claim")
    if claim is not None:
        return stop("reconcile_retry_claim" if claim["state"] in {"reserved", "ambiguous"}
                    else "retry_budget_consumed")
    if f["code"] not in TRANSIENT_RUNNER_CODES or f["evidenceKind"] != "provider_runner_event" or f["testStarted"]:
        return stop("manual_diagnosis_keep_verdict")
    if not p["retryEnabled"] or p["actionScope"] != "single_check":
        return stop("scoped_retry_not_enabled")
    if v["state"] != "terminal":
        return stop("wait_for_inflight_observation")
    if v["outcome"] == "passed":
        return stop("collect_exact_authoritative_result")
    if v["outcome"] not in TRANSIENT_RUNNER_CODES:
        return stop("manual_diagnosis_keep_verdict")
    if (v["latestRun"], v["latestAttempt"], v["latestAllocation"], v["outcome"], v["receiptSha256"]) != (
        f["run"], f["attempt"], f["allocation"], f["code"], f["receiptSha256"]
    ):
        return stop("reconcile_observed_attempt_before_retry")
    if (action is None or action["intentScope"] != "single_check" or action["affectedChecks"] != [scoped]
            or not timestamp(f["observedAt"]) <= timestamp(action["verifiedAt"]) <= observed
            or (now - timestamp(action["verifiedAt"])).total_seconds() > MAX_VIEW_AGE):
        return stop("cannot_prove_exact_action_closure")
    if b is None:
        return stop("retain_verified_exact_build_first")
    build(b)
    m, r = b["manifest"], b["receipt"]
    if (m["target"] != selected or m["provider"] != v_provider
            or m["inputSha256"] != p["inputSha256"] or m["buildKey"] != p["buildKey"]
            or f["buildManifestSha256"] != b["manifestSha256"]
            or r["manifestSha256"] != b["manifestSha256"]
            or any(m[k] != r[k] for k in ("provider", "artifactId", "artifactSha256", "sizeBytes", "run", "attempt", "allocation"))
            or r["producerConclusion"] != "success"):
        return stop("retain_verified_exact_build_first")
    verified = timestamp(r["verifiedAt"])
    if (r["availability"] != "verified" or timestamp(m["createdAt"]) > timestamp(f["observedAt"])
            or verified < timestamp(m["createdAt"]) or verified > observed
            or (now - verified).total_seconds() > MAX_VIEW_AGE
            or (timestamp(m["expiresAt"]) - now).total_seconds() < p["minimumReuseSeconds"] + LOAD_MARGIN):
        return stop("retain_verified_exact_build_first")
    return {
        **result,
        "next": "reserve_one_retry_for_review",
        "retryIntent": {
            "intentId": intent_id,
            "slot": 1,
            "provider": p["provider"],
            "scope": "single_check",
            "affectedChecks": deepcopy(action["affectedChecks"]),
            "actionReceiptSha256": action["receiptSha256"],
            "retryOf": {"run": f["run"], "attempt": f["attempt"], "allocation": f["allocation"]},
            "firstFailureReceiptSha256": f["receiptSha256"],
            "buildManifestSha256": b["manifestSha256"],
            "buildVerificationReceiptSha256": r["receiptSha256"],
            "artifactId": m["artifactId"],
            "buildProducer": {"run": m["run"], "attempt": m["attempt"], "allocation": m["allocation"],
                              "receiptSha256": r["producerReceiptSha256"]},
            "artifactSha256": m["artifactSha256"],
            "artifactSizeBytes": m["sizeBytes"],
            "artifactExpiresAt": m["expiresAt"],
            "dispatch": False,
        },
    }


def strict_object(pairs):
    out = {}
    for name, value in pairs:
        need(name not in out, "duplicate-json-key")
        out[name] = value
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence_json", type=Path)
    args = parser.parse_args(argv)
    try:
        with args.evidence_json.open("rb") as f:
            raw = f.read(MAX_BYTES + 1)
        need(len(raw) <= MAX_BYTES, "input-too-large")
        doc = json.loads(raw, object_pairs_hook=strict_object)
        print(json.dumps(plan(doc), sort_keys=True, indent=2))
    except Invalid as error:
        print(f"invalid-evidence: {error}", file=sys.stderr)
        return 2
    except (OSError, ValueError, RecursionError):
        print("invalid-evidence: unreadable-input", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
