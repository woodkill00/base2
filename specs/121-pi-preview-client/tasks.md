# Tasks

- [x] C01 Add disabled opt-in example and agent/user documentation.
- [x] C02 Implement bounded strict configuration parsing and local-only doctor.
- [x] C03 Provide paired shell wrappers with error status propagation.
- [x] C04 Test disabled/missing/invalid/duplicate/injection/private-value handling,
      unsafe files, fresh paths and wrapper invocation; inspect artifact boundaries.
- [ ] C05 Verify actual PowerShell execution and required repository assurance/CI.
- [ ] C06 Integrate authenticated private client with Feature123 server contracts;
      test real enrolled caller isolation, host-key verification, outage/revocation,
      image promotion and project denial before enabling requests. Blocked on approved
      installed Pi integration; do not add arbitrary SSH execution in its place.
- [ ] C07 Run separately approved end-to-end acceptance and release closeout.

### Read-only status slice of C06
- [x] Verify dedicated enrollment locally, then validate the exact request/response contract offline.
- Analysis: alias fallback, executable SSH directives, unbounded output, JSON type coercion,
  duplicate keys and stale responses could make unrelated access look successful.
- [x] Refined tasks: require a single explicitly bound private enrollment, enforce fixed transport
  options, limit bytes and wall time, bind the complete reply to a fresh request, and
  run one authenticated status check. Keep every other remote verb blocked.
