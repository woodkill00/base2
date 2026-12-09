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
The default dispatch mode still generates only. On a disposable local host,
after applying migration 0046 with the same dedicated worker role configured,
explicitly opt one new queued attempt into the foreground bridge:

```sh
./scripts/site-wizard-dispatch.sh <attempt UUID> --preview \
  --node-modules /path/to/lock-matched/react-app/node_modules \
  --pinned-base-images /path/to/preloaded-images.json
```

The clean checkout must match the configured commit. The operator bridge
re-reads the private receipt against the admitted job, builds only the
attempt's child layers without network or pulls, and starts the existing
guarded loopback launcher. It rechecks the exact generated revision, child,
expiry and active membership before staging, before starting, and before
printing the local URL. After that, it checks authority every five seconds
and closes the attempt's preview on denial or database errors. The edge has
its own bounded lease if the process is killed abruptly. The locally printed
URL is not a release claim or public API field. The request ledger never stores
the URL, credentials or local receipt. Ctrl+C closes the foreground pilot.
If cleanup cannot finish, use the existing attempt-scoped recovery command
for the Compose resources and inspect/remove only derivative tags labelled
for that exact attempt; do not use a broad Docker prune.

The portal still does not start Docker or provide the preview URL. The
integrated operator bridge is distinct from the synthetic native harness
below; require a real local Docker and PostgreSQL verification of the bridge
before claiming M1 acceptance.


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
above. Helper references must be pinned repository digests. For the three
Base2 application roles, the harness accepts either pinned repository digests
or exact local tag-and-image-ID records created by the preloader described
below. API, Django and web images must carry the exact source revision label. The harness compiles each generated web child with its own profile and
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

The browser pilot submits a site request and checks or cancels it. It shows
only the owner's attempt ID and generation status, with next steps. After a
stale or conflicted cancellation it requires an explicit status refresh; if
access is no longer available it removes the previous receipt. Starting a
new attempt is explicit and retains the form details for editing. The trusted
operator uses the explicitly opted-in foreground command; the UI does not
start Docker or claim an artifact is a running preview. The native Chromium
test uses a synthetic owner and the disposable PostgreSQL ledger, disables
traces/screenshots, and can be run from the Playwright wizard portal config.
Do not paste a production token into the local test service.


A browser preview link is not enabled by this pilot. The ledger portal holds
a bearer for same-origin requests only; the preview is a separate
operator-local TLS process. The supported architecture has no trusted
same-origin ingress connecting them. An independently reviewed local broker
would need to authenticate the producer and bind the actual running project to
one current attempt, actor, revision and lease; confirm membership at navigation;
and allow only that exact preview while revoking it on loss of access. A
browser URL or health flag is not such a receipt. Do not return the operator
address, use a bearer in a link, or add an arbitrary-target proxy.

The three standalone rendering journeys intercept requests in Chromium and
do not start a ledger, Docker, or a provider. Run them only after the local
Wizard bundle build:

```sh
cd react-app
BASE2_WIZARD_PORTAL_UI_FIXTURE=1 node node_modules/playwright/cli.js test \
  --config playwright.wizard-portal.config.mjs local-wizard-portal-ui.spec.ts
```

These checks cover keyboard status, narrow forced-colors reflow, stale
cancellation and access loss; they are not the three timed native owner runs.

### Preparing the six images without a registry push

On the same **disposable** Linux Docker host, use the OCI locks in
[`scripts/config/site-wizard-native-images.json`](../scripts/config/site-wizard-native-images.json).
These lock official Docker Hub linux/amd64 manifest leaves, checked against the
registry’s reported platform and each leaf’s SHA-256. The starting tag context
is Python 3.12 Slim Bookworm (API), Python 3.12 Slim (Django), Node 24.20.0 Alpine,
Nginx 1.27.3 Alpine (web and edge), PostgreSQL 16 Alpine and Redis 7.2 Alpine.
Tag movement does not resolve or change these pins at run time.

```sh
# Plan only: no image or Docker calls.
./scripts/site-wizard-native-preload.sh

# Disposable authorized native host only:
inputs="$(mktemp)"
trap 'rm -f "$inputs"' EXIT
./scripts/site-wizard-native-preload.sh --run > "$inputs"
./scripts/site-wizard-native-acceptance.sh --run \
  --source-commit "$(git rev-parse HEAD)" \
  --node-modules /path/to/lock-matched/react-app/node_modules \
  --pinned-base-images "$inputs"
```

The preloader extracts an archive of only the three tracked build contexts at
the exact clean checkout revision, pins every existing Dockerfile `FROM` in
temporary copies, and anonymously acquires approved images with a new empty
Docker config and no build tokens. It captures each locally built image ID
and validates its source label. It emits exactly six inputs for the native
harness without retagging helper images or pushing a registry. The native
derivative build then uses the same engine's local image store; use Docker's
default local engine builder, not a remote or isolated Buildx driver. The
normal checked-in Dockerfiles may need public package-mirror egress for apt,
apk, pip and npm during **preload**; a base-image digest is not proof of the full
fresh build's immutable private dependency inventory. The actual generated
child's derivative layers stay network-disabled. No production data,
credentials, secrets, images, or provider sessions are needed. Release-grade
security and reproducibility checks are separate.

These scripts are intended for a disposable runner. Preload refuses to
overwrite an existing exact app base tag and does not delete preloaded
official images; destroy the disposable runner after verification. Observe
build completion, exact source SHA, verified previews count of two and
external deliveries of zero, plus successful resource cleanup. Never
interpret an infrastructure failure or unexecuted native run as a pass.

### Hosted verification option

Existing pull-request jobs do not invoke this dedicated harness, and rerunning
a compile/smoke workflow is not equivalent. The smallest hosted verification
is a temporary, same-repository, owner-controlled **draft** pull request with
a dedicated opt-in `pull_request` job and a bounded Ubuntu hosted runner.
Restrict the job to the intended same-repository test head and draft state;
use only read access, check out the exact **head SHA** with credentials not
persisted, add no secrets or environment deployments, and do not use
`pull_request_target`, which would load elevated base context. For review,
compare the run trigger/head SHA and the acceptance summary against the
intended checkout; retain only sanitized test evidence. Case-specific
creation and dispatch are separate from this entrypoint. A brand-new
`workflow_dispatch` only on the test branch cannot be invoked directly:
GitHub requires the workflow on the default branch for that event.
[GitHub workflow events](https://docs.github.com/en/actions/reference/events-that-trigger-workflows#pull_request) ·
[Manual run requirements](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/manually-run-a-workflow).
