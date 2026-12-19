# Base2 full-preview runbook

This runbook creates one short-lived 4 GB DigitalOcean preview from an exact merged commit. It exposes only Traefik on ports 80/443, uses Let's Encrypt staging, and protects every operator surface with an exact public-host allowlist plus independent edge authentication.

## Vaultwarden records

For an explicitly authorized Google GIS popup trial, supply
`--google-client-id-file` to the full-preview launch command. The input must be
an owner-only regular file containing only the client ID (maximum 512 bytes),
resolved privately from `base2/GOOGLE_OAUTH_CLIENT_ID`'s `value` custom field or
legacy managed Notes. Never pass the value on the command line. The browser and
API receive the same ID; only configured images permit the fixed GIS endpoints
in CSP. Without this option Google remains disabled. This does not enable the
separate authorization-code flow or supply a client secret. Real consent/MFA is
human-driven, and readiness is not a successful sign-in receipt.

Keep these owner-only records; never put their values in Git, command history, reports, or Discord:

- `base2/digitalocean.api-token`: login item, token in **Password**; read/write Droplet, Domain, and SSH-key scope only.
- `base2/full-preview.operator`: login item, username and generated password. The private resolver derives an htpasswd line; the raw password is used only by the outside-in/browser gate.
- `base2/full-preview.flower`: a different login item and password; the hash must differ from the operator hash.
- `base2/pgadmin`: pgAdmin application login; it remains behind edge auth.
- `base2/django-admin`: Django application login; it remains behind edge auth.

Resolved JSON, raw username/password files, SSH keys, generated htpasswd files, state, and evidence directories must be owner-only (`0600` files, `0700` directories). The resolver must write them outside the repository.

## Preflight and archive

Use `base2-obsidian` by default. An explicitly approved `ember-studio` preview
uses the same Base2 project, one-preview limit and teardown rules. Select the same
profile in the policy and launch commands. The launcher verifies the exact JSON
digest, site ID and Git commit comment in the source tar before provisioning.
A Git comment alone cannot authenticate the source. For signed archive preparation,
see [the Base2 descriptor workflow](../../docs/pi-preview-client.md#preparing-an-offline-base2-release-descriptor). The unified launcher
uses the matching tracked `profilePath`. Owner login provisioning and the dedicated
Obsidian browser checks remain restricted to the reference profile.

From the native WSL checkout on merged `main`:

```bash
test -z "$(git status --porcelain)"
commit="$(git rev-parse HEAD)"
site_profile=base2-obsidian
profile_digest="$(sha256sum "site_profiles/$site_profile.json" | cut -d" " -f1)"
install -d -m 0700 "$HOME/.local/state/base2-full-preview/input"
archive="$HOME/.local/state/base2-full-preview/input/base2-${commit}.tar"
git archive --format=tar --output="$archive" "$commit"
chmod 0600 "$archive"
./digital_ocean/scripts/bash/full-preview.sh policy --site-profile "$site_profile" --domain woodkilldev.com --owner-cidr "PUBLIC_IP/32" --ttl-minutes 60
```

Use the exact current public IPv4 as `/32` (or public IPv6 as `/128`). Private router addresses and broad networks fail closed. Confirm the readiness receipt says `letsencrypt-staging-only` and `ready_for_live_approval` before live mutation.

## Separately approved launch

After resolving the private inputs, invoke the portable module. Paths below are examples and must point to owner-only files:

```bash
run_id="base2-full-$(date -u +%Y%m%d-%H%M%S)"
.venv/bin/python -m digital_ocean.scripts.python.full_preview_live \
  --credential-file "$PRIVATE/do.json" --source-archive "$archive" \
  --ssh-private-key "$PRIVATE/id_ed25519" --ssh-key-id "$DO_SSH_KEY_ID" \
  --operator-auth-file "$PRIVATE/operator.htpasswd" --flower-auth-file "$PRIVATE/flower.htpasswd" \
  --probe-username-file "$PRIVATE/operator.username" --probe-password-file "$PRIVATE/operator.password" \
  --django-username-file "$PRIVATE/django.username" --django-email-file "$PRIVATE/django.email" \
  --django-password-file "$PRIVATE/django.password" --pgadmin-email-file "$PRIVATE/pgadmin.email" \
  --pgadmin-password-file "$PRIVATE/pgadmin.password" \
  --source-commit "$commit" --site-profile "$site_profile" --profile-digest "$profile_digest" \
  --domain woodkilldev.com --owner-cidr "PUBLIC_IP/32" --run-id "$run_id" \
  --state-root "$HOME/.local/state/base2-full-preview/$run_id" --ttl-minutes 60
```

The launch order is compute, fixed bootstrap, direct-address health, transactional creation of `@`, `admin`, `swagger`, `traefik`, `pgadmin`, and `flower`, outside-in checks, then an integrity-bound lease. A failure restores the prior exact DNS set and deletes the Droplet; incomplete cleanup reports reconciliation instead of success.

After migrations and before serving, the bootstrap explicitly enables the
preview lifecycle initializer for the approved site profile. It uses canonical provision and
activation transitions with deterministic operation IDs and the non-login
`base2-preview-operator` lifecycle reference. It creates no account or permissions.
Exact active replay is a no-op; another owner/configuration, changed revision,
suspended/deleted state or another profile is rejected, never silently adopted.
This initializer is disabled by default outside the fixed preview command. The
runtime worker receives only its nonsecret probe catalog as a read-only mount.

## Live browser gate

### Owner-approved restricted preview

Pass `--preview-mode restricted` to the same `full_preview_live` module only
after explicit owner approval. The default remains `full`. Restricted mode
blocks the application media and content API families before body consumption,
prevents media Celery work, and does not start ClamAV or the media inspector.
It retains login, settings, privacy export, staging TLS, operator access controls,
and the same bounded teardown. The frontend displays a restriction notice.
This is not full media acceptance: record media functionality as **blocked**,
verify direct upload rejection, and do not run the successful-upload acceptance
as though the restricted preview could pass it. No antivirus freshness threshold
or scanner decision is changed. Operator database/admin tools remain separately
privileged and are not a way to import user media during this trial.

Load credentials through private environment injection, never as CLI values.
The supported browser command validates the exact unexpired lease before using
the SSH key. It provisions one synthetic `example.invalid` editor through a fixed
operator-only container command, never public first-owner bootstrap. An existing
organization/account blocks the operation; no user, password or grant is replaced.
Use only a fresh owned disposable preview, run once, and destroy it afterward.
Supply the synthetic signup email/password privately as `BASE2_APP_EMAIL` and
`BASE2_APP_PASSWORD`; these are separate from the server-provisioned media account.
Create a new empty owner-only evidence directory before running.

```bash
cd /home/woodkill/code/base2
BASE2_LIVE_DOMAIN=woodkilldev.com \
BASE2_LIVE_USERNAME="$(<"$PRIVATE/operator.username")" \
BASE2_LIVE_PASSWORD="$(<"$PRIVATE/operator.password")" \
BASE2_DJANGO_USERNAME="$(<"$PRIVATE/django.username")" \
BASE2_DJANGO_PASSWORD="$(<"$PRIVATE/django.password")" \
BASE2_PGADMIN_EMAIL="$(<"$PRIVATE/pgadmin.email")" \
BASE2_PGADMIN_PASSWORD="$(<"$PRIVATE/pgadmin.password")" \
BASE2_LIVE_EVIDENCE_DIR="$HOME/.local/state/base2-full-preview/$run_id/browser" \
.venv/bin/python -m digital_ocean.scripts.python.preview_browser_inputs \
  --receipt "$HOME/.local/state/base2-full-preview/$run_id/evidence/$run_id.json" \
  --owner-file "$PRIVATE/application-owner.json" \
  --ssh-private-key "$PRIVATE/id_ed25519" \
  --run-id "$run_id"
```

If Google was enabled for this preview, also supply `--google-client-id-file`
with the same private input used for deployment. The runner passes only its SHA-256
fingerprint to the browser. The required readiness check verifies the actual iframe
client, provider errors, CSP and a localized button; it does not authorize or claim
human consent/login. A missing expected client input cannot certify enabled Google.

Review the full-page Obsidian screenshot, the five operator screenshots, and the authenticated Django/pgAdmin screenshots. The gate also verifies the keyboard command palette, browser console, failed requests, anonymous denial, edge authorization, a successful Django CSRF-protected form submission, and both application logins. A preview with random or unavailable second-login credentials is not complete.

The browser gate injects the Basic authorization header before navigation only
for the exact allowlisted HTTPS operator origins. This avoids Chromium's stale
challenge/cache behavior after the anonymous-denial probe while ensuring the
credential is never attached to sibling, deceptive, insecure, or third-party
origins.

## Expiry, teardown, and owner-IP refresh

The versioned service/timer templates in `digital_ocean/systemd/` call the same integrity-bound teardown operation every minute. Before expiry, it performs zero provider actions. At expiry it deletes compute first and then only the six exact DNS record IDs. An earlier teardown requires `--early-approved` on the same command.

An owner IP change uses `refresh_full_preview_allowlist.py`. Its approval digest binds the run ID and exact `/32` or `/128` list; the update is atomic, preserves unrelated private values, emits no secrets, and must be followed by an exact Traefik recreate and the outside-in/browser gates. Broad or unapproved CIDRs perform zero writes.

Completion requires `destroyed`, the exact ownership tag returning zero Droplets, every bound DNS ID absent, no failed browser check, and redacted evidence with `secretValuesEmitted: 0`.

## Diagnose a failed SSH bootstrap

The default SSH launcher requests plain Compose and BuildKit progress. During bootstrap
it streams both output channels into an owner-only JSONL file on the launching Linux
host under `~/.base2-preview-evidence/trial-<run key>/`. The filename includes the
archive digest prefix and a unique timestamp. The terminal summary identifies the file
and the first recognized problem. Custom transports manage their own evidence.

1. Match the start record to the source commit and archive digest. Follow the service
   and numbered build step across both streams. Parallel output may interleave.
2. Look for a recognized error, exit code and the end record. A missing end record
   means capture may be incomplete. Check for omitted lines, truncation, or capture
   failures before interpreting missing information. The recorder limits each line to
   8 KiB and the transcript to 16 MiB plus its final status.
3. Keep the evidence private. The recorder retains only recognized metadata. It
   excludes arbitrary commands, environment values, URLs, headers and raw output.
   Unknown errors may require a targeted reproduction in a separately approved
   test environment. Use the same source, inputs and service as the failed step.
4. Confirm resource cleanup independently. A diagnostic never authorizes a retry,
   extends a lease, or replaces a release gate.

From the repository root, run `python -m pytest -q digital_ocean/tests/test_preview_build_evidence.py`
to simulate failure, timeout and teardown without a build or a provider account.

## Run evidence coverage

Keep the first failure separate from cleanup, missing evidence, and retries. Use the same
source, archive, workflow run and attempt when comparing evidence. An absent artifact
is inconclusive. A successful retry never changes the outcome of an earlier attempt.

| Lane | Evidence and recovery |
| --- | --- |
| Default SSH startup | The private transcript includes stream, time, recognized stage, BuildKit service and step, exit status, and bounded error categories. A recognized signed-index mismatch includes only reviewed package names and versions. Other text is omitted. |
| Preview lifecycle | See `leases/diagnostics/<run key>.jsonl` under the state root for scheduling, creation, readiness, startup, health, DNS, probes and rollback. The run key is the first 16 hex characters of SHA-256 over the run ID. The same key identifies the default launcher's private build folder when the admission tag is present. |
| Expiry or explicit teardown | The same event file reports teardown separately. A rollback request or started event is not proof of absence. Verify authoritative lease state and provider inventory before a retry. Diagnostic storage is bounded to 1 MiB per run. |
| Backend, integration, PostgreSQL and frontend | Selected commands retain the original shell behavior and report exit status, a bounded error category, recognized test counts or compiler codes and a next check. Use the job's `summary.json` from the matching attempt. |
| Targeted visual review | The matrix command records the same summary. Compare it with the matching browser artifacts and existing review receipts. No new screenshot approval is implied. |
| Security | Eight jobs report step outcomes. The Python audit and SBOM scan also summarize vetted package versions and advisory IDs in `scanner.json`. Existing raw scanner policies and blocking verdicts still apply. |

CI summaries are supplementary and retained for seven days. A finalizer attempts to
archive evidence on failure, timeout or cancellation while the runner still responds.
A hard kill, loss of the runner, missing checkout or failed artifact upload can leave
no summary. Check the original job result and the missing or truncated flags.
Never paste raw build output, environment files, headers, or authentication material
into issue reports.

Setup actions, narrow frontend skips, Chromatic, standalone end-to-end workflows,
the complete release gate and other independent workflows retain their existing
reporting. This wrapper does not cover those commands or provide a universal raw log.
Admission refusals before the lease exists also precede lifecycle capture.

Run the offline checks with
`python -m pytest -q .github/tools/test_run_evidence.py .github/tools/test_security_evidence.py digital_ocean/tests/test_preview_build_evidence.py digital_ocean/tests/test_preview_lease_v2.py`.
