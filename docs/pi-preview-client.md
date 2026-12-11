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
`plan`, `status`, `request-preview` and `request-teardown` currently return blocked
(exit 2), not successful remote actions. The Feature123 private client/server
integration is not installed or implemented by this configuration feature.

The enabled flag is not authorization. Pi-side policies must verify caller/project
and grants independently. No automatic setup/build/editor hooks are added. No
fallback to general SSH or legacy DO credentials exists. Keys, host pinning and
vault mappings stay outside the checkout; changing the project field grants no
access. Separate VS Code windows alone do not isolate OS-user permissions.

Do not export this section to React, service environments or generated deployment
snapshots. Existing Docker ignores exclude `.env*`; keep that exclusion. Public
examples remain synthetic. Current code emits fixed status codes, never env values.
