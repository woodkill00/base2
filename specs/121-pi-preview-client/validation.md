# Local configuration checkpoint — 2026-12-11

## Follow-up batch (supersedes counts below)

15 focused tests and 7 existing env-helper tests pass. Statement coverage is 98%
(97/99); uncovered are an additional unsafe-path branch and the subprocess main
guard. A reproduced parent-directory swap is now refused using descriptor-relative
no-follow opens. Command matrix/file existence, shell-boundary guard and whitespace
checks pass. Hosted repo guards now include the focused tests and PowerShell
disabled-mode/exit-code checks; those hosted steps have not run yet.

The supported assurance plan escalates this change to full scope. Release preflight
returned blocked: exact-source-repetition-evidence. No receipt was modified or gate
weakened. Full-tier execution/results must be recorded separately. Publication,
hosted CI, actual PowerShell runtime and Pi integration are still outstanding.

The repository handoff prompt is docs/pi-preview-new-session.md. It explicitly
requires a published revision and private enrollment before claiming connectivity;
GitHub access alone does not supply either. Native Windows remains unsupported
by the safe reader; WSL is the intended local runtime.

## Earlier checkpoint (historical)

Branch: vscode-codex/121-pi-preview-client. Three pre-implementation analysis
rounds documented in plan.md. No design/runtime service changes.

- 11 focused Python tests PASS (subcases cover malformed/injected/duplicate inputs).
- 7 adjacent existing environment-helper tests PASS.
- Bash syntax and actual wrapper tests PASS, including different cwd/space paths
  and blocked-operation exit status. Git whitespace validation PASS.
- Python configuration module statement coverage: 96% (85/89 statements), measured
  by existing .venv coverage tool. Uncovered: unsupported-platform guard, concurrent
  file-change refusal, irrelevant export line and main guard (the latter executes
  in the subprocess test but is not collected by this coverage invocation).
- No remote calls, secret reads, deployments or full release-gate runs.

Remaining: PowerShell execution not tested (pwsh absent in WSL); native Windows
explicitly refuses unvalidated no-follow file semantics. Paired wrapper source is
present but this is not cross-platform runtime acceptance. Full assurance/CI and
authenticated Pi integration/live acceptance remain C05–C07, not passed or waived.
The actual Pi endpoint was previously observed inactive; no current health claim.

These tests establish the configuration slice only, not a functioning remote
deployment path or comprehensive absence of defects. Existing environment helpers
were regression-tested, not modified. Docker ignores exclude env files, and the
development Compose source does not export this namespace; full generated artifact
inspection remains part of the wider Feature123 acceptance before deployment.
