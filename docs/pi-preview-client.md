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
