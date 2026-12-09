# Feature 126 synthetic public release edge

This is a **separate, default-off loopback test process**, not a route in the ordinary application. It neither creates a site nor publishes, deploys, sends email, verifies a production domain, enables public indexing, or changes the common API or frontend.

## Local operation

Use an isolated development/test database with the normal migrations and tenant-scoped workspace role. Provision any local candidate and successful release evidence through the existing trusted application interfaces; this process only reads the selected pointer. Pin the expected compiled SHA-256 from the trusted build record (also listed in `api/site_profiles/index.json`), and choose one profile explicitly. Example for the compiled synthetic `journey-reference` profile:

```bash
export ENV=test
export BASE2_LOCAL_RELEASE_EDGE_ENABLED=true
export BASE2_LOCAL_RELEASE_EDGE_PROFILE=journey-reference
export BASE2_LOCAL_RELEASE_EDGE_PROFILE_DIGEST=<verified-compiled-sha256>
scripts/site-release-local-edge.sh --port 58449
```

PowerShell uses the same variables and `scripts/site-release-local-edge.ps1 --port 58449`. `PYTHON_BIN` may select the installed Base2 runtime. To address the fixture host without changing DNS:

```bash
curl --noproxy '*' --resolve journey.example:58449:127.0.0.1 \
  http://journey.example:58449/
```

The app binds only to `127.0.0.1` with proxy headers disabled. It accepts loopback peers, the intended listener and matching synthetic canonical `Host: journey.example:58449` only. The tenant/profile is chosen from operator configuration, validated through the generated manifest registry, and matched against the independent compiled digest. A request cannot pick a profile using host aliases, tenant headers, forwarded headers, decoded paths, or query data. Read-only GET/HEAD is the only supported traffic and it is never advertised for indexing.

Default `BASE2_LOCAL_RELEASE_EDGE_MODE` is `managed`. A managed site lacking an enabled, intact active release returns 503 rather than serving legacy. An active release without the path returns 404 rather than serving a draft or the SPA index. For explicit legacy opt-out exercise set the operator-controlled mode to `legacy` with a durable legacy state: the standalone listener returns 404 with a distinct safe explanation, and never forwards to an old site or external upstream. Managed/legacy configuration disagreement fails closed. Exact-generation ETags and no-store are carried from the projected release, and no alternate cache alias is emitted.

## Verification and remaining boundaries

The focused HTTP suite validates default-off and rejected configuration, compiled digest, exact canonical host/listener/peer, forwarded/tenant header rejection, absence of fallback, raw path checks, noindex, GET/HEAD, and reviewed redirects. A synthetic Uvicorn/HTTP loopback test with a native isolated PostgreSQL server validates the full opt-in response, A → B → A rollback with three independent ETags, endpoint no-fallback, and the suspended-site condition. The native suite creates and removes only its ephemeral fixture database and uses a non-owner tenant-bound PostgreSQL role for the public pointer reads. No real domain, network proxy, production config or third-party resource was changed.

Production host admission remains intentionally unwired: it must independently prove deployed domain ownership and tenancy, trusted TLS/Host and forwarding semantics, explicitly integrated routes and alias retirement at the edge, and production read-repository/cache/rollback evidence. This local pilot does not serve form POST or versioned media bytes and does not substitute for full routed mobile or accessibility acceptance.
