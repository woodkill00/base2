# Provider-sensitive visual jobs

The Ubuntu runner label alone does not identify the provider. The shared
preflight recognizes the *actual* pinned OS, image, architecture and kernel
before setup. A different worker is a preflight failure, never a native pass.

- Check out the exact candidate and run the unconditionally blocking
  `visual-runner-preflight` step before installs, builds or browsers.
- Release runs use `python3 .github/tools/visual_runner_route.py --release`.
  The required release also verifies independently authorized evidence for both
  providers; never copy an AWS authorization record to Azure or vice versa.
- Focused evidence jobs use `--pending-plan` with a bounded JSON file under
  `.github/`. Set schemaVersion 1, exact commit and tree, and explicit
  `pending.aws` and `pending.azure` task lists. Put completed lanes in the plan
  as empty lists. Consume only the selected provider's returned tasks. Review the
  plan against the saved evidence before admission. An already-complete or
  unapproved provider does no expensive work.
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
