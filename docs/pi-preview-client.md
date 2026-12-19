# Optional Pi preview client

For a separate Codex chat, use [the fresh-session handoff](pi-preview-new-session.md).

Copy the root `.env.example` to your ignored local `.env` using the normal setup.
The `PI_PREVIEW_*` section contains references only, never passwords or tokens.
Leave disabled until private enrollment is ready. Use literal unquoted values;
interpolation, shell expressions and duplicate preview keys are rejected.

Local configuration check, from any current directory:

```bash
bash scripts/bash/pi-preview.sh doctor
```

Equivalent PowerShell entrypoint: `scripts/powershell/pi-preview.ps1 doctor`.
The current safe file reader requires validated POSIX no-follow semantics. Native
Windows returns `PLATFORM_NOT_VALIDATED`; use the WSL Bash command for now.
Both wrappers preserve the CLI exit status. `--env-file PATH` supports synthetic
tests/explicit configuration; files must be regular, bounded and not symlinked.

Missing configuration/false reports disabled. Enabled `doctor` validates local
syntax only: it does not verify SSH, Pi health, enrollment or Vaultwarden access.
Only an explicit `status` invocation can open a connection. On the enrolled Linux
workstation select the trusted, owner-private SSH configuration with
`BASE2_STATUS_SSH_CONFIG` (absolute path) and provide the approved 64-character
lowercase hex revision via `BASE2_STATUS_POLICY_REVISION`. Supply both through
private local configuration outside Git. Use the normal wrapper:

```bash
bash scripts/bash/pi-preview.sh status --env-file "$PRIVATE_PREVIEW_INPUT"
```

The single-host configuration must bind the selected alias to a dedicated identity
and known-hosts file. The client accepts a restricted subset of OpenSSH options
and explicitly pins the host key, disables agent use, forwarding, PTY and connection
sharing, and invokes only the fixed status protocol. The server determines caller
identity. Success (exit 0) verifies coordinator access for this fresh request;
website state remains unknown. Refusal, malformed data, timeout or unavailable
enrollment exits 2 with a sanitized local code. No remote stderr is displayed.
Plan, preview, teardown and all other remote operations remain blocked.

The enabled flag is not authorization. Pi-side policies must verify caller/project
and grants independently. No automatic setup/build/editor hooks are added. No
fallback to general SSH or legacy DO credentials exists. Keys, host pinning and
vault mappings stay outside the checkout; changing the project field grants no
access. Separate VS Code windows alone do not isolate OS-user permissions.

Do not export this section to React, service environments or generated deployment
snapshots. Existing Docker ignores exclude `.env*`; keep that exclusion. Public
examples remain synthetic. Current code emits fixed status codes, never env values.

### Cached preview health (offline only)

The optional Python request builder and reply parser in `scripts/python/pi_preview_health.py`
implement the staged Feature124 schema from OpenClaw PR 656 at
`b804075bedc13c2c9c402fa3096f8720408d0558`. Request construction requires explicit
opt-in. The application and wrappers have no health transport or health CLI action.
A handled read returns an outcome and a reason. Refusal, invalid data and transport
failure have no outcome. Local time can downgrade evidence at display time.

**Proposed producer mapping, pending review.** For the API, reuse the boolean
`ok` from `api/startup.py:evaluate_readiness` used by `GET /api/health`.
For the frontend, the existing container check fetches the SPA root. Its 200/HTML
and fallback to index.html cannot identify a release. A private adapter would
need to check the expected built index and referenced assets against a trusted
release manifest before setting frontend readiness. Neither existing response
supplies the exact three-field probe document.

Base2 deployment evidence validates `sourceCommit`, `manifestDigest` and named
artifact hashes in `digital_ocean/scripts/python/deployment_evidence.py`. These
are candidate inputs, not proof of what the running services serve. Agree on one
release artifact identity shared by both probes. Independently register its
digest and source at approved deployment, then verify each running service
against its component in that release. Do not substitute a mutable image tag,
an arbitrary evidence-file checksum, or the requested revision. The private
projection would emit only ready (boolean), revision (40 hex) and artifact_digest
(64 hex). Producer and operator must agree how a genuine readiness false is
distinguished from an unavailable HTTP 503. Use fixed approved HTTPS targets,
hostname and certificate-chain verification against the approved trust root,
no redirect following, and bounded response size/time. No endpoint was added.

### Offline producer mapping (OpenClaw handoff 145d5dc7)

`scripts/python/pi_preview_release.py` implements the agreed release and marker
format. After both images exist, a trusted publisher must select the target
platform and provide each role's original OCI image manifest bytes and descriptor.
The builder checks their size, media type and exact SHA-256. Register the canonical
release digest independently, then supply release metadata read-only outside the
images. The pure marker projection requires that registered revision and digest.
It can project API readiness from evaluate_readiness(). For the frontend, verify
the built assets for the registered serving instance. Neither projection is mounted.
HTTP 200 carries ready=true; 503 carries ready=false. The collector checks identity
before declaring a valid negative unready. Malformed 503 is unavailable, and a
positive 503 is inconsistent. No status code establishes absence.

Local Compose builds the frontend and tags the API with DEPLOY_EXPECTED_COMMIT
or local. The existing deployment evidence format has sourceCommit, manifestDigest
and named file hashes. Neither establishes a platform-specific OCI manifest for
each running role. Before activation, export/publish OCI descriptors with trusted
source/platform provenance and independently register scope, target and lease.
The offline helper validates input bytes; it cannot attest who built or ran them.

Proposed protected inspection source: a host-side, least-privilege inventory
service queries the runtime/content-store metadata for the running task and its
platform-specific image manifest, and the effective ingress backend mapping for
the registered route. Verify each serving replica against the registered role,
hash stable instance identities using an agreed canonical format, and refuse
ambiguous routes or replica sets the receipt cannot represent. Do not give the
app or collector a Docker socket. A tag, image config ID or multi-platform index
cannot supply a missing runtime manifest. Require protected receipt ownership,
scope, policy, observer and target digest checks before probing. Cap observation
expiry at both membership expiry and lease end; retain the membership digest with
the protected evidence. The OpenClaw producer owns these checks.

Proposed test PKI: an operator-owned offline test root delegates to a dedicated
preview issuing intermediate. Issue short-lived server certificates (proposed
24 hours, renew halfway through) with an exact DNS SAN for the approved preview
hostname. Keep the issuer key protected and leaf keys at the serving edge.
The collector alone loads the reviewed CA bundle by pinned hash and policy
revision. Connect to the registered public IP with the approved hostname for
SNI and verification; require TLS 1.2+, chain/expiry checks and no redirects.
For CA rotation stage an approved overlap bundle, replace and verify the leaf,
then remove the old root under a new pin/policy. On compromise disable the
profile, invalidate old evidence, rotate keys and re-enroll before resuming.
No real issuer, hostname, trust enrollment or automatic revocation is configured.

### Provenance and inspector boundary (offline design)

**Build and promotion.** The local Compose frontend context is react-app/:
Dockerfile, .dockerignore, package lock, npm settings, patches, build scripts, Vite
inputs and profile/layout/build arguments affect its output. Node and final nginx
bases must each resolve to a platform manifest. The API context is api/: its
Dockerfile copies requirements.txt and source, uses a Python base and installs OS
and Python dependencies. Record resolved package inputs as well as the recipe.
Both contexts use directory copies. A Git SHA alone cannot detect local additions,
generated files or build-time downloads. Build only from a verified clean immutable
checkout; hash the actual context after ignore processing. Include effective
Dockerfile, target stage, platform, toolchain, resolved base manifests, dependency
hashes, and allowlisted nonsecret build parameters in a versioned canonical input
inventory. Fail if inputs cannot be locked or accounted for. Never include secret
values in that inventory. Per-role inputs_digest is its canonical SHA-256.

Proposed authenticated statement projection (symbolic synthetic values):
role=frontend, revision=40hex-A, platform=linux/amd64, builder=sample-builder,
inputs_digest=64hex-B, manifest_digest=64hex-C. API has its own inputs and
subject. The trusted verifier must validate the original signed build evidence
against independently approved issuer, repository, builder/workflow revision,
source, inputs and subject; archive the original envelope and its hash. The
pure promotion function consumes only the normalized claims via a caller-supplied
verifier and compares them to protected per-role policy and exact OCI bytes.
An echo callback provides no security. No production verifier, approved identity,
reproducible dependency closure, role/platform attestation export, or protected
registration writer was established here. Do not promote either component alone.
After both verifications register the existing common manifest digest and scope
atomically; mount metadata read-only after the build.

**Effective serving evidence.** traefik/traefik.yml enables the watched file
provider, leaves the Docker provider commented out, and disables insecure API
access. traefik/entrypoint.sh selects local, minimal-canary or full-preview
templates and renders /tmp/dynamic.yml. local.docker.yml nevertheless mounts
the daemon socket into Traefik: a read-only bind is not API authorization. Do
not reuse or extend that access. Full-preview declares frontend at priority 100
and API at 200 with overlapping prefixes; the ordinary lower-priority SPA route
is expected. Refuse an unapproved competing match, tie, unsupported rule syntax,
error/disabled dependency or unknown provider. Check entrypoint, TLS, method,
Host and exact probe path against the effective rule graph, explicit or computed
priority, ordered middleware chain, rewrites, strip/add prefix, headers and
redirects. Bind the approved normalized graph and final destination to the route
digest; refuse unknown transformations. Never publish auth material from raw config.

Proposed operator adapter inputs, all scoped and read-only:
- Protected release/target registration, signed-verifier policy, lease, deployment
  generation, expected route, network and launch specifications.
- A filtered operator-side Traefik API snapshot of /api/rawdata and effective HTTP
  routers, middlewares and services. Verify provider-qualified names, errors and
  loaded edges. Rendered files or labels alone are insufficient. Support only one
  direct load-balancer server, never weighted, mirrored, failover or plugin chains.
- A host inventory broker resolving the backend alias from Traefik's network
  perspective, all A/AAAA answers, backend port/scheme, network endpoint membership,
  serving instances and readiness. Require exactly one expected network, endpoint
  and instance for each role, including when two replicas share the same image.
  Cross-check a runtime/containerd content-store platform manifest descriptor and
  original bytes, image platform/config association and unpacked running instance.
  Docker inspect .Image is a config ID; RepoDigests can identify an index. If the
  runtime cannot bind the selected child manifest to the running rootfs, refuse.
- The launch digest covers actual entrypoint, command, overrides, mounts (source
  identity, destination and mode), image rootfs integrity and execution-affecting
  settings. Refuse unapproved code overlays, even read-only ones, writable code
  paths, changed entrypoints and unexplained contract/config mounts. Inventory
  fingerprints protected configuration without exposing values. No exec, secret
  reads, writes, broad Docker socket or host access for Woody, apps or readers.

The Python checks consume normalized observations only. Missing fields or a
permission error must terminate the adapter cycle. A protected monotonic epoch
covering route reloads, alias/endpoint changes, replacements and launch changes is
required in addition to generation. Bracket the entire probe interval; recheck
both samples before accepting results. Event gaps or inspector restarts invalidate
the epoch. Fence publication against concurrent generation changes. Bound expiry
to the earliest of membership expiry, observation TTL and lease. These are sampled
claims; a compromised operator or later change remains outside the guarantee.

Proposed failure publication: append a scope/generation/sequence-bound failure
event, atomically advance the current pointer to unavailable/unknown, and retain
prior receipts. Never treat inspection failure as absence. The reader must reject
older sequences after invalidation. If the exporter cannot publish the failure,
require a separate protected freshness watermark/heartbeat or fail closed on its
loss; receipt TTL alone cannot immediately revoke previously cached healthy data.
Agree on writer, sequencing, crash recovery, watermark semantics and bounded lag
before activation. Neither the broker nor failure journal is implemented here.

**Trust ownership decision.** Prefer the candidate's existing le-staging resolver
and TLS challenge at the Let's Encrypt staging ACME directory; entrypoint rejects
other resolvers. This supersedes the earlier tentative private-issuer proposal.
Base2's deployment operator owns approved DNS names, validation prerequisites,
ACME account/storage, private leaf keys, renewal and chain delivery. A localhost
name cannot serve as the registered public staging target. OpenClaw owns independent
approval of the exact staging CA bundle hash, policy and collector-local trust
context. Connect only to the registered public IP with the approved DNS SAN as
SNI and hostname verification, validate chain/expiry, disallow redirects and system
trust expansion. Normal leaf renewal under the same approved chain needs certificate
verification; an issuer/root transition needs a reviewed overlap bundle, new policy
revision, controlled cutover and removal of the old pin. On suspected compromise
disable the profile, supersede old evidence, revoke or replace affected material
through the operator and require independent reapproval. No automatic trust discovery.

### Authority revision 2 — offline handoff

OpenClaw 83c8fbc7db9b7d2229b248ecb588ab0d7009de3a now implements the durable
authority and fixed snapshot() interface described above. The earlier failure
journal proposal is historical. Base2 prepares two closed role registrations via
role_registrations(). Per role the verified OCI manifest supplies artifact_digest
and the referenced config_digest. The verified build platform supplies the
registered spelling (linux/arm64/v8 becomes linux-arm64-v8). Protected policy
must separately supply route_digest, network_digest, backend port, launch_digest
and mount_digest. The manifest config descriptor binds a digest; native inspection
still needs to establish the running platform/config/rootfs relationship.

Synthetic inspector_fixture example: frontend and API each use port 8080 and
platform linux-amd64. A frontend backend's instance digest F must equal its sole
running instance's F; a different API instance I has its own separate mapping.
A changed mount digest, two copies of F, or a gap in the stream invalidates the
collection. Example native inputs are a loaded Host+PathPrefix rule selecting
frontend, ordered security/rate-limit middleware, one service URL with port 8080,
one DNS answer on the registered network, and one agreeing runtime endpoint.
These inputs are illustrative; the normalized fixture is not a native observation.

Proposed adapter budget for operator review: one fixed parameterless snapshot per
side of the sampling interval; one read-only effective routing graph and a scoped
inventory snapshot per call; 2-second total deadline per snapshot and 1 MiB input
cap per source. On timeout, truncation, pagination beyond budget, insufficient
permissions, unsupported rules or multiple candidate endpoints, refuse the
sample. Evaluate the registered target against the complete loaded graph, then
join network ID/address/port to runtime task and content-store manifest, config
and platform. Compare full effective launch/mount inventory to protected policy.
Bracket both snapshots with a watcher covering boot, daemon, deployment, policy,
trust, routing and endpoint lifecycle. Require complete history with identical
epoch/cursor across the interval. Never pass the socket or raw graph to the
workstation. Budget feasibility and digest canonicalization for real inputs need
agreement and native acceptance before use.

Only the coordinator reads pinned current authority. It persists begin before
sampling, fences late finish and superseded generations, and preserves failure
history. A missing/pending/invalid authority returns schema-3 unknown with no
receipt metadata. Base2 issues fresh offline request IDs and parses each answer
independently; no previous result is used on timeout/refusal/error. A stored
response alone cannot prove the current 30-second authority lease or independently
detect server rollback. Do not redisplay an earlier healthy response as current.
No watcher, lease renewal, privileged acquisition, trust-store change, protected
writer/loader or signature verification backend has been added to Base2.

### Native conformance revision 4 (offline)

Use an existing trusted local OpenClaw object database containing
`d255e03c132794a1db6f9c579d52401f402053d3`. Run from the Base2 candidate in
a fresh shell. Exporting the pinned test sources avoids importing a dirty checkout.
No installation, credentials, socket or enrollment is required.

```bash
set -eu -o pipefail
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
git -C "$OPENCLAW_REPO" archive d255e03c132794a1db6f9c579d52401f402053d3 \
  operator/scripts projects/credential-manager | tar -x -C "$tmp"
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$PWD:$tmp/operator/scripts:$tmp/projects/credential-manager"
python3 scripts/tests/conformance/pi_preview_native.py
python3 -m unittest test_preview_health_native.NativeTests test_preview_health_native.ContinuityTests
```

**Parser compatibility.** Revision 4 admits the synthetic full-preview frontend and
API routes with literal grouped Host/Path/PathPrefix matches, ordered supported
response-security headers and local rateLimit settings. Both the order and values
are fingerprinted. A nonmatching Swagger disjunction parses; selecting the guarded
Swagger route refuses. The seven retained negative cases are buffering, inFlightReq,
retry, ipAllowList, basicAuth, redirectRegex and named serversTransport. The first six
return NATIVE_MIDDLEWARE_UNSUPPORTED and the last returns NATIVE_SERVICE_UNSUPPORTED.
This qualifies the fixture, not the entire local profile, native acquisition or
the strength of any particular policy. Preserve the actual security chain.

**Remaining native boundary.** Have the operator broker authenticate its own
read-only capture channel and pin native Traefik/runtime API versions. Bound
time, bytes, graph size and endpoint count; refuse partial/error/paginated input
unless completeness is proven. Join effective routes, all reachable networks and
aliases to task/instance identity, running rootfs, manifest/config bytes, platform,
launch and mount fingerprints. Feed an authenticated retained change journal for
every relevant mutator; save source identity, boot epoch and cursor. Resume only
with verifiable contiguous replay. On retention loss, dropped events, restart
without proof, or unknown writer, invalidate then reconcile under a new epoch.
A barrier alternative requires enforceable exclusion across *all* mutators.
A heartbeat/complete flag or equal before/after snapshots is insufficient.
Use revision-3 authority CAS and its existing watermark. Renewal caps include the
original readiness/membership validity; never use a timer to revive an expired record.

**Remaining registration boundary.** For each role an approved verifier must check
issuer, builder/workflow identity and revision, source/context/build inputs,
platform, subject digest and original OCI bytes against independently approved
policy. Require evidence for both roles before promotion. Implement a restricted
publisher and separate read-only loader with authenticated ownership, exact scope,
generation, durable atomic update and rollback/replay protection. Derive the
environment-binding digest from an independently verified effective allowlist of
configuration and protected secret-version references; missing or unverifiable
bindings refuse registration. Never export environment contents, trust an app
echo or infer the binding from the running image. No live source, verifier or
protected store was supplied by the synthetic cross-repository suite.

### Trust-plan conformance and synthetic registration archive

Pinned ownership vector: OpenClaw 9f63cb55168dff5a6099c18a25a82a7a48a200bd,
test_preview_health_trust_plan.trust_fixture. With the pinned test sources on
PYTHONPATH as above, run `python3 scripts/tests/conformance/pi_preview_trust.py`
and `python3 -m unittest test_preview_health_trust_plan`. This is explicit
offline conformance; there is no CLI, live database path or default trust adapter.

Base2's Registration accepts a trusted policy/genesis and per-role input/platform
policy, a peer/receipt verifier, the pure plan checker, an archive connection and
a separate scope-specific head/CAS interface. Authorize the peer before archive
or receipt lookup. Resolve owner intent, both role receipts and the deployment
environment receipt; check exact release, scope, epoch, policy and expected claims.
A receipt verifier must resolve opaque references from protected storage, enforce
current signature trust/revocation/expiry and bind real builder or deployment
identity. Test doubles exercise these outcomes; they cannot verify real signatures.

Store complete records immutably in a transaction, then advance the external
anchor by CAS. Unpublished prepared records are ineligible. Accepted ancestry
preserves revocations, prior records and consumed references. Denied peers and failed operations go to a separate injected audit sink. Reconciliation is a separately verified
recovery assertion, not proof of health. Recovery requires an unused epoch,
new owner/build/environment receipts and a separate recovery peer. A loader
rechecks eligibility and the pinned head and returns only registration metadata.
A fresh observation is still required. Missing/inconsistent anchored records
refuse reads/writes rather than choosing another snapshot.

Tests supply a private in-memory SQLite archive and independent synthetic anchor.
Production still needs approved policy/bootstrap and immutable workflow/issuer
descriptors, signature and receipt resolvers, role-specific OCI verification and
protected environment observation, deployment/owner approval and reconciliation
authorities, real peer authorization and least-privilege private file/database
opening, synchronized policy/revocation decisions, tamper-resistant durable CAS
and failure audit storage, and reviewed crash/backup/recovery procedures.
An archive-only backup cannot establish the current head. The fixture audit sink alone cannot prove independent durability. Do not admit an existing
sequence-7 fixture genesis as a production checkpoint: a migrated checkpoint
must also preserve prior evidence, consumed approvals, epoch history and the
protected high-water anchor. Policy revision migration is not implemented.


### Operator decision packet for acquisition handoff 65f6902b

Proposals awaiting operator approval, with all actual descriptor values kept private:

| Decision | Proposed binding and approval |
| --- | --- |
| Frontend and API builds | Approve separate role descriptors for the Base2 repository, issuer, exact subject and audience, and immutable workflow path/revision plus dependency digest. Map the frontend to react-app/Dockerfile and the API to api/Dockerfile. Bind source, platform, build context/inputs and original platform manifest bytes. Select reviewed publishing workflows for each role before trusting receipts. |
| Receipt trust | Pin approved issuer roots and signature formats by purpose. Require current policy, allowed signer, validity interval and current revocation evidence on write and read. Missing or stale revocation information refuses access. Determine maximum age, rotation overlap and emergency revocation owner before enrollment. |
| Roles | Keep build principals separate from deployment binding authority, writer, recovery principal and read-only collector. Protect owner approval independently. Deployment authority verifies environment schema and protected version references against the same release and scope as both builds. Select private peer descriptors and access enforcement. |
| Durable state | Base2 operator owns transactional archive; designate a separately administered per-scope linearizable head service and append-only audit owner with independent credentials/backups. Writer may CAS the head, loader may only read it, and both may submit bounded failure codes without audit read/delete rights. Select retention, storage guarantees and incident handling for an unavailable sink. Reconcile restored archive, revocation history and consumed approvals against the surviving head; fence ambiguous restores for recovery review. |
| Acquisition topology | Prefer a same-host, operator-owned broker with a restricted local authenticated channel. Collector receives scoped evidence only. Approve kernel peer mapping, source coverage, retention floor and crash reconciliation owner. Cross-host collection requires a separately approved mutually authenticated session and replay/retention design. OpenClaw owns acquisition and authority integration. |

The offline API requires separate environment and audit adapters. A sink failure adds
a fixed note to the original exception. Inspect the protected head after an uncertain
CAS acknowledgment before retrying. A failure-audit call alone cannot prove that
a failed sink retained the event. Production needs separate loader credentials,
a read-only archive/head, and an independently monitored audit availability policy.

### Offline acquisition v2 registration fence

Run `bash scripts/bash/pi-preview-offline-acceptance.sh <openclaw-checkout>` from the Base2 root.
The original v2 replay used OpenClaw 8b19c23846b84b99a85c329ce1055061db8090da. Tests create fresh v2 capture
stores in temporary directories. The fixed collector reopens the synthetic registration archive
read-only. Each admission read obtains the head and verified plan together via load_versioned.
The plan selects a protected fixture projection through its environment commitment; both role
artifact identities must match the verified manifest. Only this fixture defines that commitment
as the digest of the entire role dictionary. Production needs an approved projection resolver.
The acquisition audit receives bounded failure records separately from registration audit.

A replacement immediately after the last registration read can race either publication or use.
For live acceptance, propose an authority-side transaction that compares the expected registration
head and records publication under the same lock as head replacement/revocation. Consumption must
also compare the current head and redeem the result in one transaction. For work outside that
transaction, define a bounded lease with enforcement at the consuming resource and explicit
revocation semantics. Refuse on missing head, outage or an expired lease. Separate read-then-write
operations across independent stores cannot implement this guarantee. Storage ownership,
transaction placement, protected projection and lease semantics require operator approval.

### Offline transaction replay

The combined runner now pins OpenClaw 09347f827e07cc897183e98da44ce05bf0162310.
The verified Base2 collector view and checked v2 receipt seed a disposable FixtureAuthority.
Its synthetic observation expires at fixture time 106. Only owner operations, publication
and consumption inside that SQLite domain serialize at commit. The separate Base2 archive
and head do not participate. Copying the initial head cannot make those stores atomic.
Production requires an operator-approved transaction shared with the authoritative Base2
head or an enforced lease. Any external effect after consumption must independently enforce
the expected head at its own commit. A lost acknowledgment requires recovery before reuse.

### Shared owner adapter at OpenClaw 7289e220

The offline runner now includes the shared adapter suite. Base2 installs one new scope
per database explicitly. SharedRegistration and SharedEvidence serialize registration
changes, publication and redemption on independent connections to that same database.
The older FixtureAuthority tests remain regression coverage. The independent witness
can veto a read but cannot supply the transactional head. A commit followed by a
witness outage fences access until reconciliation. A simultaneous archive rollback
during that gap requires independent durable intent history and recovery checks.

Only the trusted owner may provide the path, policy, scope mapping and local resolvers.
The protected projection must resolve both original OCI identities, approved routes,
environment and generation. The grants resolver must authenticate the current admission,
measurement and continuous mutation guard inside the transaction, rejecting superseded
or revoked inputs. It supplies each grant's binding, subject and validity interval.
The fixture uses synthetic claims and a separately checked v2 receipt. Live acquisition
state and independent signature verification remain external integration requirements.
A recovery marker invalidates prior publications. Before allowing recovery, independently
check the head, audit, watermark and clock under exclusive service ownership.
Redemption grants no action. External effects require their own expected-head fence.

### Inventory replay at 260fc3b1

The pinned runner now includes inventory tests. New disposable scope databases install
capture_gate in the same migration as registration and evidence. The guarded replay
uses OwnerGuard.grants and inventory_check, a connected local socket pair, synthetic
terminal pages and a fresh two-role measurement. Recovery requires reacquisition.
DeploymentProjection compares independent normalized approved and observed records
inside the owner transaction. Deployment providers still need authentication and
complete effective routing, network, image, launch, mount and configuration coverage.

The tracked profile tests apply ordered middleware and named transport to normalized
fixture routes after synthetic template substitution. redirectScheme and redirectRegex
remain refused. Whole effective router selection and native reload coverage require
deployment-host evidence. The signature test uses disposable Ed25519 keys and a
single-signature DSSE profile. Production signer enrollment, workflow authentication,
revocation freshness and protected receipt issuance remain prerequisites.

### Fenced host replay at 2ecd0ff6

The combined runner includes host and relay suites. The full-preview synthetic render
matches the pinned fixture. The web upgrade and two protected root redirects are
checked as routing metadata only. Secure frontend and API fingerprints are registered
before capture. Both signed build statements and the independently supplied deployment
projection are rechecked during evidence operations using disposable trust inputs.

The source hold database is separate from the owner database. Recovery after an
uncertain commit checks the held session, invalidates owner evidence and the inventory
gate, then requires fresh reconciliation and acquisition. The offline TLS exchange
runs in memory. Production requires durable local transitions on each host, authenticated
idempotent acknowledgments, independent recovery evidence, and bounded supervised I/O.
Do not carry a SQLite transaction across a network call or allow unfenced owner access.

### Connected collector replay at ca108d8a

The pinned runner exercises independently connected TLS endpoints on local socket pairs.
The owner migration adds collector_flow beside registration, evidence and capture_gate.
The dedicated source migration adds source_flow beside holds and challenge tombstones.
Only new disposable databases are initialized. Use one supervisor per scope and retain
the independent head witness. No endpoint may open its peer's database.

For each immutable export generation, hold a supervisor-opened producer-owned directory
descriptor (0750 or stricter) through capture. Require single-link regular files (0640
or stricter, no symlinks), independent SHA-256 pins and a common generation witness.
Export routing-0.json, contiguous network/instances/images-N.json pages (0 through 7,
1–16 records per page, explicit terminal flag), and exact <manifest digest>.manifest
and .config blobs. Bound each file before allocation to 65536 bytes. Require complete
effective routing and errors, alias membership, redacted launch and mount information,
independently verified environment commitments and original OCI bytes. Preserve all
page and policy pins independently of the exporter. Never expose the daemon socket.

The inactive collector examples under specs/121-pi-preview-client/packaging require
the pinned OpenClaw package and dependencies in a root-owned immutable code directory.
The disabled-only preflight checks configuration shape. No credential loading, listener
or activation unit is supplied. The supervisor must enforce protected parent ownership,
root-owned single-link configuration, dedicated group, identity validity and rotation,
clock and disk bounds, exclusive access and independently verified startup witnesses.
Run check_owner_startup under the owner startup lock before serving existing state.
Fresh bootstrap requires a separately reviewed baseline. Require independent audit,
backup and rollback checks before any recovery marker.

On interruption isolate both peers. Match the session and its owner event sequence.
Invalidate owner eligibility and independently authenticate the entire recovery proof
before releasing any outstanding source hold. A lost final acknowledgment can leave
a committed redemption and a released hold. Verify terminal source history, never
repeat the action, and require fresh acquisition. These tests share a synthetic guard
and measurement process. Production must convey authenticated generation, continuity,
measurement and invalidation evidence between supervised hosts without remote SQL.

### Independent supervisors at OpenClaw 0f12f511

The combined runner exercises source-owned export and native capture, then a separate
authenticated measurement frame. Base2 binds grants, inventory validation and the
commit fence to one supervised collector. The synthetic approver computes expected
page and OCI pins before export. It uses the same fixture inputs, so production needs
a separately authenticated inventory authority. The test recovery signer checks
committed invalidation and the referenced publication before signing a fresh challenge
and high-water mark. Startup and recovery use disposable witnesses.

The OpenClaw bundle still needs a reviewed Base2 owner package including registration,
projection, signed-build verification and its cryptography dependency. Pin both artifacts
independently. Require exclusive supervisor wrappers, authenticated local startup and
rollback receipts, protected private TLS configuration and clock, filtered effective
host exports and enforced mutation exclusion. Bind source measurements to the approved
HTTPS profile. Verify the deployment lease, backup restore, emergency revocation and
teardown before a separately authorized trial. Never retry a committed consumption
when its acknowledgment is missing.

### Installation readiness replay a549dc1f

The pinned launch suite runs filtered broker publication, signed owner registration,
TLS measurement and separate recovery entrypoints. It starts measurement in a clean
Python process before the bounded worker forks. Forking a threaded supervisor inherited
enough virtual memory to exhaust the worker's 128 MiB limit in combined tests.
Keep measurement isolated and verify actual response framing under the proxy.

The private response formatter emits one Content-Length and uncompressed JSON.
The existing SPA fallback and public API dependency report cannot directly supply
that contract. A protected responder must derive each role's readiness independently,
bind it to the approved release and enforce a dedicated TLS target policy. Preserve
public endpoints and refuse redirects. Test both 200 and 503 through actual ingress.

Direct full-preview bootstrap checks /etc/preview-evidence/managed before transfer
and again under /run/base2-preview-mutation.lock before extraction and Compose.
The manager must own the marker and take the same lock during transitions. This
advisory lock cannot mediate other recipes, daemon restarts or uncooperative writers.
Input transfer still precedes the lock. Require isolated per-run staging and enforced
writer restrictions before using this workflow on a supervised deployment.
Recovery must remain separately authorized for the exact pending session. Pin both
packages and signed release inputs, verify protected state ownership and rollback
history, and practice teardown before granting any live trial.

### Managed installation replay 28a10780

The combined runner exercises the managed service wrappers with separate temporary
role directories, dedicated TLS identities and synthetic 0400 config and approval
files. Each inventory page and OCI blob uses a new Unix packet connection with
kernel peer credentials and a pinned export. The fixture uses one OS UID. Prove
distinct broker and source UIDs and directory protection on the deployment host.
The managed measurement test runs the isolated interpreter under a multithreaded
parent with 160 MiB reserved. A test-only child dialer connects disposable socket
pairs. The worker keeps TLS verification and its 128 MiB address-space ceiling.

Base2 ManagedDeployment takes the bootstrap lock and requires the managed marker
before entering the independent manager lock. Inject only prebound synchronous
deploy, reload, restart and teardown operations. Never invoke the unmanaged SSH
bootstrap from the executor. Check approval against the exact action, release,
scope, generation, expiry and revocation. A pending ticket blocks admission.
Inspect completion or rollback and journal continuity independently before
reconciliation. A terminal teardown cannot be reconciled into another deployment.

Trial sequence after separate approval:

1. Verify both pinned artifacts and restore isolated backups. Drain all writers and
   sessions. Verify the current registration, event watermarks and independent anchors.
2. Stage disabled packages and per-role credentials. Enforce sole manager ownership,
   protected marker and lock paths, private database directories and broker ACLs.
   Validate managed preflights and denied direct access before enabling any session.
3. Install the source interlock under BEGIN IMMEDIATE, validate both schemas and
   commit only on success. Bootstrap and independently reconcile a fresh generation.
4. Run one scoped deployment under the approved budget and lease. Verify effective
   routes, signed image pair, private responder framing and complete journal coverage.
   Run one managed capture and redemption. Check actual observation outcome.
5. Demonstrate revocation and interrupted-session refusal, authenticate recovery,
   then require fresh acquisition. Stop on any unresolved identity or history gap.
6. Drain, preserve both ledgers and audit, perform terminal teardown and independently
   verify resource absence, DNS restoration and credential revocation.

## Preparing an offline Base2 release descriptor

The release owner supplies an independently approved commit, tree, site ID and
SHA-256 of the exact tracked profile JSON. The input is a plain, unprefixed
`git archive --format=tar` of the full commit. Keep the archive in private
storage outside the checkout. A Git archive contains committed files only.
The caller must separately establish release eligibility, including review
of the committed files, the required integration verdict and approved source.

Use the internal Python API from the repository root. Pass the trusted local
Base2 checkout and archive as paths. The signing service supplies an in-memory
Ed25519 key under its own policy. Do not place the key or other credentials
in the archive, environment template, command line or repository.

```python
from hashlib import sha256
from scripts.python.pi_preview_prepare import prepare

claims, descriptor = prepare(
    archive, repo=checkout, source=approved_commit, tree=approved_tree,
    site=approved_site, profile_sha256=approved_profile_digest,
    issued=issued_epoch_seconds, expires=expiry_epoch_seconds,
    private_key=signing_key,
)
artifact_digest = sha256(descriptor).hexdigest()
```

Use `base2-obsidian` for the Base2-only Vaultwarden rehearsal. The separate
`ember-studio` profile exercises offline website selection only. It does not
select another vault project or extend the broker's scope.

The producer checks the Git PAX commit comment, the selected profile's
identity and digest, the Git tree and the full archive SHA-256 against a
separate local Git export. A missing commit, divergent archive or changed
profile blocks signing. The extra export uses private temporary storage and
a 120-second Git timeout. Allow space for a second archive of up to 1 GiB.
The maximum descriptor validity window is one hour.

The Pi's v1 artifact digest identifies the exact signed descriptor bytes.
The `payload_sha256` claim identifies the larger source tar. The
`manifest_sha256` claim hashes the canonical JSON release fields before the
time window is added. The receiver must independently trust its expected
claims, current public key, time and authorized descriptor digest. Call
`scripts.python.pi_preview_descriptor.stage` to verify and privately stage
the archive without extracting it. Keep the signed descriptor and archive
together under release retention policy. Delete disposable rehearsal files
after verification. Never retain test signing keys as deployment credentials.

Run the offline checks with
`python3 -B -m unittest scripts.tests.test_pi_preview_prepare scripts.tests.test_pi_preview_descriptor scripts.tests.test_pi_preview_payload`.
These checks use disposable keys and do not grant execution, contact the
provider, issue a release verdict or replace the full release gate.
