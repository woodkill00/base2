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

### Offline cached health contract (OpenClaw PR 656)
1. Task: build a fresh schema-3 request and validate synthetic replies; review readiness inputs.
2. Analysis: status authenticates coordinator access only. Echo equality in Python can
   confuse booleans and integers; a fresh server result can expire before display.
3. Refined tasks: enforce canonical byte equality, classify refusal separately from
   transport loss, check receipt metadata and both clocks, and test the CLI network block.
4. Second analysis: keep this adapter callable only by explicit offline consumers.
   Do not register a transport or add public diagnostics; check real marker provenance separately.

### Producer revision 1 — offline packaging
1. Task: identify frontend/API packaging inputs and project existing readiness to exact marker bytes.
2. Analysis: local Compose builds and the API commit tag do not identify the platform-specific
   OCI manifests. Two arbitrary hex strings could just as easily be config or index digests.
3. Refined tasks: accept publisher-selected OCI image manifest bytes only; match their exact
   byte hashes to independently supplied descriptors. Reproduce the coordinator's shared vector
   and reject invalid packaging, wrong source/release binding, and non-boolean readiness.
4. Second analysis: artifact integrity, publisher provenance, running membership, and TLS trust
   are separate checks. Keep the adapter pure and leave membership/lease verification with
   the coordinator. No HTTP route or health transport is required for these tests.

### Source provenance and runtime inspection design
1. Task: trace both Docker build contexts and the file-provider serving graph. Identify the trust boundary between byte integrity and approved builder identity.
2. Analysis: Compose selects tags and arguments. A valid OCI blob alone supplies neither an authenticated builder statement nor evidence that any route serves it. A shared socket, app echo, or rendered template cannot close these gaps.
3. Refine: require verifier-authenticated statements for both roles; independently match policy, source, inputs, platform and OCI subject. Check normalized protected routing/instance observations before and after collection; retain failures and forbid ambiguous or partial inventory.
4. Second analysis: bracket equality misses ABA changes without an independently maintained change epoch. Insist on a trustworthy epoch, generation and expiry; refuse unsupported topology and leave trust adapters unmounted.

### Authority revision 2 conformance
1. Compare producer_fixture and inspector_fixture to the local promotion and inspection drafts.
2. Analysis: the old flat generation/epoch and nested backend records cannot represent event gaps, config identity, mount policy, port or endpoint-to-instance linkage.
3. Refine: derive role registrations from authenticated build claims and OCI bytes plus protected route policy. Replace the draft snapshot shape. Check a fresh schema-3 request after a healthy read and keep authority internals out of the client.
4. Re-analysis: durable fencing and freshness leases belong to the coordinator. A pure client can reject a replay for a fresh request but cannot independently detect a dishonest coordinator or revoke a retained old result.

### Native records and renewal revision 3
1. Task: compare actual file-provider templates and the pinned native and renewal fixtures.
2. Analysis: normalized registration alone misses source-byte, route-grammar, security-chain and continuity discrepancies. Ordinary Base2 unit runs do not execute the coordinator's renewal CAS.
3. Refine: run a separately invoked, pinned cross-repository fixture suite. Compare Base2 promotion and snapshot admission to the actual native parser, and exercise the authority in temporary synthetic storage.
4. Re-analysis: parser refusal is the safe expected result for unsupported protected routes. No transport, middleware changes, public schema extensions, or imitation of the authority writer belong in Base2.
