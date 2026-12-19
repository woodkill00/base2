# Base2 known CI incidents (advisory)

`ci-known-incidents.json` is a repository-owned catalog of confirmed historical observations, not a release verdict, exception list, or retry policy. A known incident can still have open work.

Run the locally reviewed entry point from a trusted checkout:

```sh
python3 -m scripts.python.ci_known_incidents OBSERVATION.json \
  --repo /path/to/base2 --catalog-ref TRUSTED_COMMIT --candidate CANDIDATE_COMMIT
```

The observation is exactly `run`, `attempt`, `job` (positive integers), `head` (the workflow's recorded SHA), `profile`, `scope`, and `evidenceClass`. Copy only independently confirmed sanitized facts. A closeout row identifies a failed stage, not a verified cause; the current observer does not automatically supply a trusted profile/classification for every job. Unknown or mismatching observations go to the repair ledger. Do not assign a known case from a log fragment, identical step name, or repeated exit code alone.

To add a row, record a bounded cause, the exact source identity and profile, a reviewed focused regression path, and the existing gate owner if one actually enforces the boundary. Use `fixCommit: null` if missing evidence or policy qualification remains; do not claim a config check or Azure no-work is a fix for absent native AWS evidence. An actual verified fix needs an exact commit and an explicit `checkPaths` list. The tool checks ancestry and these input paths on the candidate; a reverted or edited guard cannot inherit the unchanged result. Ancestry does not establish a native pass.

Default use is read-only: no workflow dispatch, fixes, automatic retry, or new gate dependencies. A future trusted observer must load the catalog from the approved base or trusted observer SHA, never the PR being assessed. Review visibility and retention before emitting safe metadata; do not assume public-repo artifacts are private. Unknown scanner classifications are deliberately not cataloged as solved without an authenticated case and a focused regression. Preserve the existing CI security threshold.

The trusted workflow-run observer opts in via `--trusted-catalog-ref` bound to the
same default-branch commit as its checkout. It offers at most one fixed-format
Actions step-summary annotation. It does not add any artifact contents, access logs
or infer a runtime profile anew: a profile identifies the archived incident only.
Unknown, conflicting or unavailable evidence is not a match. Candidate ancestry
and input drift review remain a separate offline CLI operation requiring local
commit objects. Neither entrypoint can authorize a rerun or establish release proof.
