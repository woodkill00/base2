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
