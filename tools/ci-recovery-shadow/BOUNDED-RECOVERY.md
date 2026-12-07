# Bounded recovery action shadow planner

This separate strict action layer does not revise the original advisory planner,
dispatch a retry, write a claim, or change release status. Run from repo root:

```sh
python3 tools/ci-recovery-shadow/bounded_recovery_action.py tools/ci-recovery-shadow/bounded-recovery-example.json
python3 -m unittest discover -s tools/ci-recovery-shadow
```

The example is synthetic, including its time, and is not a live indication that
any GitHub job is retryable. It emits a proposed reserve-for-review intent only.
The corresponding independent producer was successful on attempt 2; the failed
consumer was on attempt 1. Those attempts are not interchangeable.

## Conditions required together

- One exact repository/head/tree/base and logical workflow/job/check. The trusted
  adapter observed a complete fresh provider view and independently looked up
  the complete durable retry ledger for that same key. No path from CI output
  may claim that either lookup was complete.
- A retained first-failure receipt matching the provider view's first-failed
  digest. A recognized provider runner eviction, loss or boot outage must have
  occurred before the check started, on the exact latest failed run, attempt and
  allocation. A raw log line, canceled job, wrong runner, timeout, test
  assertion, reference error, generic setup failure or unknown evidence is not
  eligible. A later green observation never deletes the first failure or
  changes the required qualification verdict.
- The exact candidate's original successful build producer (provider, workflow
  build key, run, attempt, allocation and producer receipt) and original
  requested artifact. The manifest must match the failed consumer's receipt,
  and the artifact verifier independently confirms retained immutable content
  ID, digest and byte size against that same producer. The expected build-input
  digest is a trusted policy fingerprint, not just the Git tree. There must be
  enough retention for the check plus a safety margin; a rebuild, replacement,
  failed producer, stale verification or different attempt is not reuse.
- A fresh provider-action closure receipt for the same failing allocation
  proves the action affects exactly the selected check. An adapter must
  inspect actual provider behavior and the complete dependency graph. In
  particular, GitHub's job rerun may rerun dependent jobs; never classify such a
  rerun as single-check when it includes any additional check, including
  release or deployment jobs. Unsupported/ambiguous closures emit no intent.
- At most one claim for the exact candidate and logical check, even across
  provider or artifact replacement. A reserved or ambiguous claim must be
  reconciled; dispatched or consumed claims exhaust the budget. A future
  execution service must atomically reserve the stable key in durable storage,
  check authorization and exact current evidence again before dispatch,
  reconcile uncertain delivery rather than blindly retry, and verify the
  resulting run and exact input. The offline planner does none of those things.

Hashes tie normalized fields together; they are not authentication. Only pass
reviewed normalized evidence from a trusted provider/build/ledger adapter.
The planner does not fetch APIs, authenticate attestations, verify bytes
independently, infer missing evidence, upload raw logs, or decide policy.

The required check's verdict is separate. Preserve the first-failure receipt
and safe underlying evidence before planning recovery. Provider adapters and
required gate policies must continue to reject skipped or incomplete checks.
