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

### Parser revision 4
1. Task: replay the hash-verified revision-3 fixture, then isolate the changed expectations.
2. Analysis: three of ten parser outcomes change. Accepting all middleware would hide unsupported access controls; testing only an API winner would miss the SPA fallback.
3. Refine: assert each supported policy's selection and fingerprint, both public paths with the ordered chain, explicit protected selection, and the seven retained refusals.
4. Re-analysis: parser compatibility does not authenticate the source or install a verifier/store. Keep the broker review and Base2 acceptance backlog separate from implemented code.

#### Base2 implementation backlog and offline exit criteria

- **B1 — Verify both build envelopes.** Existing promote() matches normalized claims and original OCI subject bytes. Missing: a verifier for an operator-approved attestation format and trusted builder/workflow/issuer/repository policy. Freeze canonical material inventory (source tree, filtered context, Dockerfile, target, platform, base manifests, locks, toolchain, allowed build parameters). First fixtures: valid independent frontend/API statements; swapped role, wrong signer/workflow/ref, changed context/base/platform, manifest/index confusion, malformed envelope or revoked signer must prevent *both* promotions. Approval needed: issuer/trust roots, builder identity, accepted workflow revision and provenance source. A mock verifier is not acceptance.
- **B2 — Bind environment configuration.** Define a versioned canonical per-role allowlist and protected secret-version references, with an independently authenticated effective-binding observation. Fixtures: reordered equivalent inputs yield the same digest; missing/extra keys, reference-version drift, raw secrets or evidence from the wrong generation refuse. Keep raw values out of receipts and logs. Approval needed: binding authority, protected source and reference version semantics.
- **B3 — Publish and load one registration generation.** Existing code prepares in-memory role records only. After B1/B2 pass, design a single authenticated writer transaction binding both roles, release/target/scope, policy, environment bindings and generation. Use separate read-only credentials and a protected monotonic head; validate ownership, exact schema, completeness, digest and generation on every load. Temporary-store fixtures: failed second role, writer crash before/after commit, partial file, stale reader, concurrent writers, symlink, denied permission and rollback. Reject mixed generations or fallback to superseded registrations. Approval needed: owner/group, durable storage, recovery and revocation policy.

#### Capture-authentication review (proposed, uninstalled)
Use mutual peer identity plus protected socket ancestry locally or dedicated scoped mTLS remotely; bind source, collector audience, profile/scope, registration and policy before acquisition. Atomically consume a fresh challenge and bind the deadline, payload and OCI bytes to the authenticated response. Reject replay across connections/boots, stale policy or revoked credentials. Require coverage of all providers, entrypoints, reachable networks/aliases, runtime images and mount/launch/environment sources with bounded pagination, version checks, terminal markers and a verified barrier. Test missing pages and mid-capture mutation.
On restart verify durable epoch, checkpoint, retention floor, high-water mark and contiguous replay covering *all* relevant mutators. Hash chaining or Docker events alone cannot prove completeness. On retention loss or an unverifiable interval persist failure/watermark, refuse renewal, reconcile under a verified barrier and start a fresh observation. If invalidation cannot be committed, fail closed; do not certify immediate global revocation during an outage. A 30-second lease, heartbeat or matching snapshots cannot restore lost history. OpenClaw owns the proposed broker/authority boundary; these are acceptance requirements, not passing native tests.

### Offline trust/store review
1. Task: exercise the exact OpenClaw trust fixture for both builders, deployment binding, writer, recovery and collector.
2. Analysis: plan hashes do not authenticate the writer, receipt issuer or owner approval. A transactional database restored with its head can replay a revoked release. Consuming approvals before both roles verify breaks retry semantics.
3. Refine: inject verifier, policy review and independent CAS anchor interfaces; prepare immutable records first, publish only by changing the anchored head. Resolve only that head and verify its ancestry. Require fresh epoch-bound proofs and reconciliation for recovery. Test faults, role separation, reuse, races, stale backups and loader refusal.
4. Second analysis: synthetic adapters demonstrate ordering/invariants only. No file enrolled, no live store constructor, no authenticated issuer or rollback-resistant anchor provisioned. Reconciliation and fresh observation remain independent admission stages.

### Acquisition handoff / registration audit boundary
1. Tasks: verify both role receipts and deployment evidence, separate reader access, audit all refusals, exercise restart/replay and revocation.
2. Analysis at 000764e2 against OpenClaw 65f6902b: authorization runs outside write failure handling; the failure table shares the archive and its own exception masks the first failure. Reads lack audit. Deployment evidence shares the builder verifier.
3. Fixed tasks: require an independent environment verifier and append-only failure sink; classify authorization/read/write failures without copying peer input. Preserve original exception if append fails. Run reader through a query-only archive and read-only head. Exercise interrupted publication, replay and restored archive against independent head/audit.
4. Second analysis: injected adapters model separation only. Bound tests to offline conformance and preview regression suites. External durability, authentic peer identity, atomic revocation policy and native capture require operator decisions.

### Offline integrated acceptance
1. Exercise original OCI bytes, purpose-bound build evidence, environment receipt, on-disk registration and a single acquisition challenge in one fixture.
2. Analysis: promotion accepts injected normalized claims. Acquisition hashes the role records, whereas the Base2 head also binds sequence, scope and approvals. Identical roles can survive a registration change.
3. Refine: require authenticated statement bytes and independent signer/workflow and revocation checks. Reopen an archive read-only. Draft inert role-specific workflows and test each refusal at its owning interface.
4. Second analysis: file fixtures cannot establish independent live durability. Fence a changed registration head across issue/accept in the coordinator before any live acceptance.

### Shared evidence owner integration, 3d6ccac9 / 7289e220
1. Task: use a single scope database for registration CAS and evidence operations.
2. Analysis: the archive writer commits before external CAS. Reusing that commit inside a shared transaction breaks serialization. The file-backed v2 checker also cannot run inside the callback.
3. Refine: split persistence from registration validation. Use BEGIN IMMEDIATE and transaction-local reads, a fixed collector, independently verified projection and pair grants, independent rollback witness and audit. Exercise contention, replay, revocation, uncertain commits and recovery.
4. Second analysis: the witness must fence a lost acknowledgment until reconciliation. Pair checks require current admission and generation through publication. Offline adapters use synthetic grants only. Run combined pinned regression suite.

### Protected inventory replay 329c805d / 260fc3b1
1. Install the capture gate with the owner schema and connect guard grants at both evidence operations.
2. Analysis: the earlier grant doubles cannot detect a mutation between measurement and redemption. Full preview YAML requires explicit synthetic substitutions before parsing.
3. Refine: use connected disposable local sockets, fixed providers, approved projection and independent reconciliation. Exercise tracked middleware in order and reject redirects. Verify signed synthetic build statements against pinned test keys.
4. Second analysis: guard recovery requires fresh capture. No host completeness, production key trust or cross-host lease follows from local tests.

### Host and relay replay 71665fe6 / 2ecd0ff6
1. Compare the synthetic render before registration. Exercise both protected role fingerprints from the complete routing projection.
2. Analysis: the existing local tests supply normalized pages and invoke evidence directly. They cannot establish source hold ordering or a lost acknowledgment.
3. Refine: reuse registration and guard setup, insert bounded host providers and a single fenced service per scope. Keep the source store separate. Test interruption, restart, recovery and new challenge.
4. Second analysis: offline TLS and synchronous transactions establish local ordering only. Keep authenticated deployment sources and durable distributed acknowledgments as explicit activation blockers.

### Connected endpoint replay 6cea9cac / ca108d8a
1. Integrate separate source and collector correlation with signed owner registration and pinned snapshot files.
2. Analysis: the earlier relay runs synchronously. Connected source reads require a thread-local registration connection. Final ack loss can leave a committed redemption and a released hold.
3. Refine: use bounded connected TLS pairs, independent ledgers, exact recovery evidence, duplicate and delayed frames. Check all Traefik modes use the file provider and remove the unused daemon mount.
4. Second analysis: validate inactive preflight and startup refusal on ambiguous ledgers. Local synthetic state cannot attest exporter integrity or identity enrollment.

### Supervised remote evidence replay 344d46a1 / 0f12f511
1. Pin the package and export two-role inventory. Compose separate owner and source supervisors.
2. Analysis: existing connected tests measure via a shared guard. Remote grants must come from authenticated collector state. An unresolved session blocks normal supervisor startup.
3. Refine: independently compute approved page pins, verify startup witnesses, use separate recovery-only connections and signed invalidation evidence, then reacquire under fresh supervisors.
4. Second analysis: test failure before export publication and after owner commit. Keep supervised normal operation separate from privileged recovery. Only disposable synthetic storage and TLS.

### Launch replay c55c6953 / a549dc1f
1. Exercise filtered broker export, pinned measurement and the launch/recovery paths with Base2 owner verification.
2. Analysis: the SPA fallback and API readiness schema cannot serve registered markers directly. Recovery needs a scoped pending-state exception. The full-preview bootstrap mutates Compose directly.
3. Refine: use protected marker framing over disposable TLS, permit only the approved recovery session, serialize bootstrap and refuse direct changes under managed ownership. Test synthetic broker pins and receipt loss.
4. Second analysis: static recipe exclusion needs manager enforcement for other mutators. Proxy framing and deployment permissions require a separately authorized trial.

### Managed integration 7d61bebf / 28a10780
1. Replay isolated HTTPS, authenticated packet inventory and managed recovery across separate disposable state directories.
2. Analysis: the worker intentionally discards inherited descriptors. Substitute the synthetic dialer inside its isolated interpreter. Bind the owner through the collector supplied by collector_session.
3. Refine: use a new packet pair per pinned object, fixed deployment operations with the existing host lock, durable pending tickets, one-use approvals and terminal teardown. Test contention and interrupted reconciliation.
4. Second analysis: same-UID packet tests cannot establish distinct host identities. Production still needs host enforcement and independent approval providers. No runtime action in this batch.

### Platform replay 774b5e3f / 5fbc23fd
1. Bind the four ticket-only manager actions to a separate executor and signed completion mirror. Run native projections through the guarded exchange.
2. Analysis: a reserved ticket precedes execution. Automatic restart in development Compose violates Engine launch requirements. Recovery and journal verification need separate keys and fresh local heads.
3. Refine: use fixed handlers, check the committed dispatch row before mirroring proofs, exercise changed signatures, witness expiry and managed recovery. Provide an inactive managed restart override and private readiness mapping.
4. Second analysis: synthetic launch pins cannot establish installed mount or daemon behavior. Preserve ordinary development settings and keep real host capabilities disabled.

### Bounded trial replay 12f1eba4 / 9c6b5654
1. Preserve the direct descendant of f9acf47e. Run synthetic WSL tests only, one bounded session per case and one combined regression pass after targeted repairs.
2. Analysis. High priority: remote inventory process substitution hides a failed producer and timeout diagnostics dump container logs. Reproduce with a partial fake Compose result. A consumed receipt alone can also represent unhealthy evidence.
3. Refine. Stop on missing tools, partial or ambiguous inventory, report only bounded stages. Correlate healthy samples to current registration, generation and durable publication/consumption. Reject stale, replayed and changed evidence.
4. Second analysis. Keep the provider bootstrap separate from managed recipes. Exercise the same registered owner and independent source with disposable fixtures. No activation or recovery on failure.

5. Offline results. Partial service inventory, duplicate names and raw log emission addressed in full-preview-remote.sh and test_full_preview_systemd.py. Trial receipt, unhealthy, expiry, head and session checks passed in pi_preview_managed.py. Real isolation, active session cancellation and host-enforced recipe custody remain unverified.

## Offline factory batch from 892deff
- [x] F01 Reproduce size mismatch (745625600 vs 16777216 bytes), bind archive,
      revision, site and expiry in signed metadata and test tampering.
- [x] F02 Check private streaming, overflow, interruption and no replacement.
- [x] F03 Exercise two synthetic sites with OpenClaw verification and journal.
- [ ] F04 Live use blocked pending enrollment, host, release and approval gates.

- [x] F05 Check archive commit metadata and reject modified content even with a matching header. Test wrong trees, profile substitution, size limits and descriptor staging offline.
