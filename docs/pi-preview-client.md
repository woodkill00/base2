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
