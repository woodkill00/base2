# Tasks

- [ ] Register every main CI workflow and validate inventory drift.
- [ ] Add safe job identity/outcome receipts and metadata reporting for every observed supported trigger.
- [ ] Distinguish skipped, timed-out, canceled, absent and missing evidence, including on success.
- [ ] Keep report identities origin-bound across attempts and validate evidence privacy.
- [ ] Verify locally and with hosted no-network/no-deploy canaries; do not claim untested failure paths.

## Evidence and rollout

- The isolated branch canary exercises a real success, failure, command timeout and intentional skip. Its overall red conclusion is intentional; the independent `verify` job must be green and confirm each of the four receipts is retained on the correct attempt.
- A cancelled runner may not execute post-steps. The trusted default-branch observer reports that absence; it never writes a fake receipt. A green policy or guidance stage does not certify a skipped probe or placeholder chaos test.
- On-demand exact-PR inventory (from a trusted checkout with a read-only GitHub token): `python3 scripts/python/ci_evidence.py --repo woodkill00/base2 --expect-pr NUMBER --output /tmp/base2-evidence.json`. No associated run is reported as not observed, not necessarily skipped. Named artifacts from older workflows are run-scoped and unverified for the specific attempt unless separately bound.
- Hosted verification of every original workflow and enabling the widened observer on the default branch remain rollout gates. Do not treat the isolated canary as proof that a new required merge policy is active.
