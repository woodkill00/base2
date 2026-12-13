# Implementation and review

Source baseline: ada05a00129fa4233185dbc44dd5a929a598ffc5.
Budget: offline standard-library tests, synthetic files, no builds/provider calls,
vault reads, dependency installation or Pi mutation.

Use the existing .env.example with PI_PREVIEW_* opt-in settings. Dedicated Bash
and PowerShell scripts call a shared Python CLI. Read configuration as bounded
UTF-8 data, not environment exports or shell code. Select only fixed keys, reject
duplicates, malformed assignments, unknown namespace keys and invalid identifiers.
Do not use the permissive/interpolating shared env helper. Non-preview variables
are ignored and never logged. Missing enable flag means disabled. Reject malformed
namespace syntax even while disabled; do not validate/use inactive field values.

Doctor reports only local configuration validity, explicitly not connectivity or
authorization. Plan/status/request commands remain blocked until the private
Feature123 integration is installed and its protocol/enrollment are verified.
Do not invent a live command or treat an SSH alias as sufficient authorization.
There is no subprocess, socket, credential resolver or general SSH fallback here.

Analysis round 1: existing env helper expands variables and loses duplicates.
Add strict dedicated parser and injection/duplicate negative tests.
Round 2: a configured alias is not enrolled identity; current Pi endpoint inactive
and plan-only. Separate config-ready from runtime-ready and keep execution blocked.
Round 3: env files may be special files/symlinks or oversized; add bounded safe
reading and sanitized failures. Check Docker ignores and explicit Compose env
mapping; do not export settings into services/frontend or alter baseline design.
Remaining gaps are explicitly assigned in tasks rather than claiming live readiness.

Follow-up analysis: ancestor checking alone left a time-of-check/time-of-use race.
Added descriptor-relative no-follow traversal and a directory-swap reproduction.
Focused tests were not initially in hosted CI: added explicit repo-guard steps,
including real PowerShell checks on the existing Ubuntu runner. Added a repo-only
handoff that distinguishes GitHub access from workstation/private enrollment.

Read-only status supersedes the initial transport deferral for that verb alone. Use the existing wrappers and a separate fixed-command SSH transport. Bind the reply to all six request fields and their canonical digest, with strict JSON types and a ten-second output deadline. Keep identity, pins, policy selection and live evidence outside Git.

## Offline factory
Bind a compact Ed25519 signed descriptor to a content-addressed archive
and an independently approved site. Stream up to 1 GiB into private storage
and publish without overwriting. No deployment grants or remote commands.

The owner supplies an approved source, tree, profile digest, window and in-memory signing key. Compare Git archive metadata, selected profile, tree and the whole archive against a fresh canonical Git export before signing. The consumer independently verifies the envelope and payload. Retain only safe digests and test results for rehearsal. Preserve full release checks before activation.
