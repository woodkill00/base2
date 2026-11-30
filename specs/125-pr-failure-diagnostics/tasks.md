# Tasks: PR Failure Diagnostics

- [x] T001 Inventory automatic PR workflows and define evidence, identity and safety contracts.
- [x] T002 Test report states, retries, forks, pagination, unavailable data, private name handling and workflow coverage.
- [x] T003 Implement collector, Bash/PowerShell wrappers and trusted observer.
- [x] T004 Document the current-head repair and resubmit loop; verify syntax and run synthetic acceptance.
- [ ] T005 Verify a hosted non-green PR run after enabling the observer on the default branch (requires separately approved merge).
- [x] T006 Red/green replay for targeted run/attempt, actionable failure links,
  no-job/blocked states, and scope boundaries.
- [x] T007 Separate independent test steps without weakening existing checks;
  preserve targeted diagnostics and run the workflow structure regressions.
- [x] T008 Verify deliberate failing and corrected fixtures through the CLI;
  record unverified hosted behavior and export the updated patch.
- [x] T009 Implement and test dry-run, exact-head/local-tree guards, one
  deterministic E2E recipe, single push, and bounded new-head verification.
- [x] T010 Repair the hosted frontend guard mismatch without relaxing its policy
  and pin the known-compatible E2E runner on the current draft.
- [x] T011 Remediate the dependency findings on draft #91 with narrow updates,
  including the separately hash-pinned media inspector; verify audits, the
  dependency policy, tests and frontend/Storybook builds without skipping gates.
- [x] T012 Pin patched matching amd64 inspector builder/runtime images after
  checking their registry package inventories; retain the hosted image gate.
