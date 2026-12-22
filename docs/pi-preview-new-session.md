# Fresh-session handoff

This file describes an unfinished integration, not a deployment authorization.
Use branch `vscode-codex/121-pi-preview-client` until merged; do not assume that
main or a GitHub connection already contains these files. Publication/CI must be
verified before sending this handoff to a repository-only session.

## Copyable prompt

```text
Work in the connected Base2 repository on Feature 121, optional Pi preview client.
First verify that docs/pi-preview-new-session.md exists in the selected revision;
if not, stop and ask for the published feature branch. Do not recreate missing work.

Read AGENTS.md, .specify/memory/constitution.md, specs/121-pi-preview-client/*,
and docs/pi-preview-client.md. Inspect Git status and preserve unrelated changes.
Use a native WSL checkout for local website builds. Do not assume any paths,
credentials, SSH identities, Pi reachability or previous-chat memory exist here.

The existing root .env.example contains PI_PREVIEW_ENABLED, PROJECT, SSH_ALIAS
and PROFILE settings. Doctor validates configuration locally. Only explicit status supports the private
read-only enrollment documented in docs/pi-preview-client.md; all mutations remain blocked. Do not claim a successful doctor
means enrollment, connectivity, authorization or live deployment is working.

Run the focused offline tests and repository-supported assurance plan. Review the
remaining C05-C07 tasks and refine tasks -> analysis -> fixes before implementation.
Reuse existing Base2 Dockerfiles, Compose, assurance and deployment entrypoints;
preserve the approved Obsidian/Volcano design. Never add a competing build engine.

The Pi coordinator is a separate OpenClaw Feature123 dependency. Ask the owner for
its approved protocol/revision and a privately enrolled restricted connection when
needed. A GitHub connection alone does not provide local WSL, Pi or Vaultwarden
access. If unavailable, continue safe offline work and report the exact blocker.
Do not invent an SSH endpoint or bypass the blocked path with general SSH/DO tokens.

Keep secrets and enrollment outside the repository and chat. Read only allowlisted
configuration; never print .env, passwords, tokens or vault contents. The Pi must
enforce project authorization independently of client-provided labels. Separate
editor windows do not isolate same-user credentials. Keep build payloads isolated.

No live provisioning, DNS changes, spending, deployment, restart or cleanup is
authorized by this prompt. Present the exact candidate, required evidence and
bounded approval request before those operations. Report passed, failed and blocked
checks separately; do not mark the integration complete before real acceptance.
```

## What the owner must eventually provide privately

- A published revision containing this work and an actual local execution environment.
- A restricted, enrolled SSH alias with verified host key, or approved replacement
  private broker, plus allowed project/profile references. No secrets in this file.
- Access to the reviewed coordinator protocol and installed-version evidence.
- Fresh approval for any exact live resource/TTL/cost/teardown envelope.

No one-time enrollment can be safely derived from a public repo alone. If only
GitHub tools are available, the new chat can inspect/edit/test where supported,
but cannot honestly prove workstation-to-Pi connectivity.
