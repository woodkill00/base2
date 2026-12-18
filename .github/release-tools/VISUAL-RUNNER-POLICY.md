# Provider-sensitive visual jobs

The Ubuntu runner label alone does not identify the provider. The shared
preflight recognizes the *actual* pinned OS, image, architecture and kernel
before setup. A different worker is a preflight failure, never a native pass.

- Check out the exact candidate and run the unconditionally blocking
  `visual-runner-preflight` step before installs, builds or browsers.
- Release runs use `python3 .github/tools/visual_runner_route.py --release`.
  The required release also verifies independently authorized evidence for both
  providers; never copy an AWS authorization record to Azure or vice versa.
- Focused evidence jobs use `--focused-plan` with one bounded JSON plan under
  `.github/`: schemaVersion 1, exact candidate commit and tree, and one nonempty
  `tasks` list. Both eligible workers must be able to run that same list with
  their own setup and references. Run it once on the assigned worker; no second
  run or separate backlog is required by routing. Record the actual provider in
  the result. If a separate release rule needs evidence from a specific profile,
  a result from the other profile cannot satisfy it.
- A reference refresh preserves reviewed image hashes and thresholds. Collecting
  a pixel comparison on one provider does not authorize a native run on the
  other. Never replace the actual gate with a comparison or preflight verdict.
- The repository guard and the required full release execution audit all
  workflow YAML. If adding an indirect provider-sensitive wrapper, register its
  job or entry-point marker in the checker. Setup and native steps using
  `always()` explicitly depend on successful preflight; reporting may still
  run after a failure. Policy changes themselves need owner review.

Update the approved image/kernel policy only with evidence for the newly
qualified profiles and the corresponding protected provisioning pins.

On a hosted image rollover, a blocked receipt reports only the bounded observed
OS, architecture, image and kernel. Use that receipt to qualify the replacement
profile, not to fall back to a different provider's evidence. The required
release verdict rejects an absent policy-success marker even if the execution
job reports success; the immutable gate inventory is unchanged.

Before queuing reference review, run
`python3 .github/tools/visual_runner_readiness.py --head "$(git rev-parse HEAD)"`.
It reports both profiles together. Refresh only missing or stale approvals from
evidence for that exact profile and current render inputs. Saved current evidence
can be reviewed without replaying browsers. Repo guards report the same decision
early; the release job blocks on it before package setup and still checks the
protected signatures and native gate. The browser job itself runs once on the
assigned qualified worker.
