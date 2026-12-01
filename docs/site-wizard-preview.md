# Local site wizard preview pilot

The factory runner writes a validated child source tree to its private attempt
directory. It compiles the selected checked-in design theme, name, navigation,
optional modules and noindex metadata through the child's existing profile
generator. API and Django choose that child with `SITE_PROFILE`. For the
frontend build use the same `SITE_PROFILE` build argument (or
`VITE_SITE_PROFILE` outside Docker). A generated child receipt is **not** a live
preview.

The separate preview launcher is for a trusted local operator only. It does
not accept remote Docker configuration, pull images, build images, read a
production environment file, expose a raw Docker socket to containers, or
invoke provider services. It is not a public API. It expects:

- A private `BASE2_WIZARD_STATE_ROOT`, the same exact
  `BASE2_WIZARD_SOURCE_COMMIT` as generation, and that attempt's successful
  generated artifact.
- A supported local Linux environment or WSL with the existing Base2 Python
  virtual environment, local Unix Docker socket, Docker Engine 28+ (Docker
  describes the [older loopback publication behavior](https://docs.docker.com/engine/network/port-publishing/)),
  a Compose release supporting `up --wait`, and OpenSSL.
- Six trusted image references already available to the local engine, supplied
  as a small JSON object over stdin. Keys: `edge` (Nginx Alpine with timeout),
  `postgres` (major 16), `redis`, `django`, `api`, and `web`. Use pinned
  full repository digests for base images. The three built child images can
  instead be operator-local references:
  `{"ref":"base2-wizard-web:<attempt UUID without hyphens>","id":"sha256:<full local image ID>"}`
  (substitute role names for API and Django). Expected child image labels:
  `org.opencontainers.image.revision` = exact source commit and
  `dev.base2.preview.profile` = the generated profile ID. The web image also
  requires `dev.base2.preview.csrf` equal to
  `base2w-<attempt UUID without hyphens>_csrf`. Pass that exact value as the
  `SITE_CSRF_COOKIE` web build argument. Never set this argument on existing
  non-opted profiles.

Use `./scripts/site-wizard-preview.sh start <attempt UUID> < images.json` from
the local checkout. The foreground launcher prints a loopback URL only after it
checks the actual port and expected guarded TLS endpoints; it does not print
credentials. It leaves the attempt-specific owner password and local
certificate in the owner-private `<attempt>/preview/` directory; trust only
that exact certificate using approved local browser tooling, rather than
bypassing TLS validation. The Basic user is `owner`. The preview serves only
the selected child and a small allowlist of private upstream API routes.

Run one foreground launcher per opted-in attempt. Ctrl+C or expiry tears it
down. If killed without running cleanup, the edge stops serving within the
60-minute lease; recover owned resources with
`./scripts/site-wizard-preview.sh stop <attempt UUID>`. The launcher does not
delete the generated source artifact. It refuses cleanup when project labels
show resources that do not belong to the specified attempt. Keep synthetic
data only; successfully stopping a preview deletes its isolated pilot volumes.

The `started_unverified_pilot` status means the local port, process setup,
TLS guard and child identity probes passed. It does not certify full native
milestone acceptance. Still verify real form persistence; two distinct
previews in one browser context with separate child authorization; revoking
one while the second stays usable; explicit port-conflict recovery; approved
mobile/desktop visuals; and timed guided pilot runs. No Docker daemon is
available in the verification workspace, so the native Compose stack and
these browser/DB outcomes remain unverified.

## Local request ledger path (separate from the preview)

The local operator may explicitly start the request service with the paired
site-wizard-local-api scripts. It binds only to literal 127.0.0.1 and rejects
other Host values, forwarded proxy identity, unbounded JSON, and non-owner
sessions. Set BASE2_WIZARD_PILOT_SITE and BASE2_WIZARD_SOURCE_COMMIT (full Git
SHA). Use a recent existing Base2 test owner/admin bearer session and the
matching X-Tenant-Id. This service is deliberately not a route of the shared
public FastAPI app. Do not put a bearer token in a URL or Browser storage.

Use the documented Base2 PostgreSQL role bootstrap and Django migrations. To
enable dispatch in that disposable fixture, separately provision
SITE_WIZARD_WORKER_DB_USER as a restricted NOINHERIT role before migration
0041; do not reuse the schema owner or any service runtime role. Set the
local operator's BASE2_WIZARD_WORKER_DSN to that role via the usual approved
secret channel, plus BASE2_WIZARD_STATE_ROOT. The paired site-wizard-dispatch
scripts admit exactly one queued attempt ID. PostgreSQL checks active membership
and account status at claim and before recording the result. Do not deploy that
dedicated worker role to production. If authority is revoked mid-run, a private
artifact is not admitted or linked. The operator must remove only that
attempt's retained private output under the existing local retention rules.

Native PostgreSQL acceptance exercised a real authenticated request, a dedicated
worker claim, source export of a real child, generated profile and receipt.
The request UI and preview launcher are still separate; no browser integration
or native Compose receipts are claimed here.


## Native synthetic acceptance runner

Use the opt-in runner on an **authorized Linux Docker host** with the prerequisites
above, Node and Playwright Chromium already installed, and the root checkout at
the clean exact commit being tested. Running without `--run` only returns the plan
status and creates no resources:

```sh
./scripts/site-wizard-native-acceptance.sh
./scripts/site-wizard-native-acceptance.sh --run \
  --source-commit "$(git rev-parse HEAD)" \
  --node-modules /path/to/lock-matched/react-app/node_modules \
  --pinned-base-images /path/to/preloaded-images.json
```

The base image JSON contains the six role-to-repository-digest references named
above. For this harness, all six input references are pinned digests; the
preloaded API, Django and web base images must carry the exact source revision
label. The harness compiles each generated web child with its own profile and
cookie selection using dependencies whose adjacent lockfile matches byte for
byte. It builds small derivative layers with networking and pulling disabled,
copying only compiled child profile or build output. It never prepares or
downloads the base images or the browser itself.

The run verifies a real synthetic Gallery list/detail and Contact submission
for each child, one browser context with an intentionally shared cookie jar,
pairwise TLS-guard denial for the other child, exact child-scoped CSRF on both
Contact requests, the persisted disabled/unsent outbox row, and that stopping
the first leaves the second usable. Chromium trusts only the two generated
test certificate keys. All browser requests are kept inside the selected
localhost origin. Resource cleanup is scoped to the two attempts and their
labeled derivative images. A cleanup failure keeps private recovery metadata
locally for the operator; respect the emitted attempt IDs.

This harness does not claim transitive source lock verification of a locally
preloaded base image beyond its repository digest and revision label. Record
that provenance separately. It also does not replace the timed guided runs
or native visual approval required by the spec.

## Standalone browser pilot

Build the standalone operator UI from the locked React dependencies:

```sh
cd react-app
node node_modules/vite/bin/vite.js build --config vite.wizard.config.mjs
cd ..
./scripts/site-wizard-local-api.sh --serve-portal --port 58426
```

With the disposable pilot ledger and site ID configured as above, open
http://127.0.0.1:58426. Use a recent authorized **local test** owner/admin
session from the same Base2 installation. The portal accepts the access token
only in the local password field and holds it in tab memory until End local
session or reload. It does not set cookies or use Web Storage. The server
listens only on IPv4 loopback, rejects requests from other browser origins and
serves only the three named build assets with a restrictive content policy.
The portal is not part of the main app or normal site build.

The browser pilot submits a site request and checks or cancels it. The trusted
operator still runs the separate worker and preview commands; the UI does not
start Docker or claim an artifact is a running preview. The native Chromium
test uses a synthetic owner and the disposable PostgreSQL ledger, disables
traces/screenshots, and can be run from the Playwright wizard portal config.
Do not paste a production token into the local test service.
