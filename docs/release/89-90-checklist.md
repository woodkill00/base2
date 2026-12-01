# Base2 release checklist: PR #89 and PR #90

## Waiting items for PR #89

The last verified [draft #89](https://github.com/woodkill00/base2/pull/89) candidate, `f96227f78fffde6767da0827f2b025e325b90353`, passed nine workflows. The [security run](https://github.com/woodkill00/base2/actions/runs/46611356433/job/142517137078) passed the container build, signed updater, and process isolation tests. Its independent severity check still blocks release.

- [ ] **OpenSSL:** Check for the signed 3.5.10 LTS release. Verify its signature and checksum, match the nine findings, and confirm Python and shipped executables load the intended libraries. Run SSL, native wheel, and media tests.
- [ ] **Expat:** Retain the signed Ubuntu 24.04 fix from [USN-9276-1](https://ubuntu.com/security/notices/USN-9276-1). Check that Canonical’s machine-readable advisory and Anchore’s database recognize the patched version. Rescan the unchanged image inventory before starting CI for a feed-only change.
- [ ] **Privilege launcher:** Validate the maintained `setpriv` replacement. The upstream 2.42.4 candidate passed a local Noble smoke test but failed both launcher-only security scans on CVE-2026-53613. Do not ship it. A signed Azure Linux build is now an alternate candidate: its shipped binary passed the Noble runtime smoke test, and both vendor-context package scans returned no blocking results. Full container scanning, accurate package provenance, identity and capability drop, signer denial, and fail-closed behavior still require native validation.
- [ ] **glibc:** Check for a supported package or verified scanner-data correction for [CVE-2016-20013](https://ubuntu.com/security/CVE-2016-20013). Keep binary compatibility; do not switch C runtimes merely to obtain a different scan result.
- [ ] **Release verification:** Run both unchanged security gates against the complete rebuilt image inventory, verify full exact-head PR checks, and preserve review history when merging. Verify the resulting main commit. No threshold changes, waived findings, or skipped native acceptance.

## Scheduled checks

- Daily at **14:15 Europe/Tirane (13:15 UTC)**, **December 1 through December 14, 2026**, ending sooner when the waiting items clear.
- **December 1 only:** If the signed OpenSSL release is pending at the first check, check again at **18:15 Europe/Tirane (17:15 UTC)**, after the announced release window.
- Record material changes with version, evidence and remaining blocker. Do not rerun unchanged hosted CI just because a check time arrives. Review items still open on December 14 rather than silently extending the schedule.

## PR #90 work in parallel

- [x] Apply the PostgreSQL repair and verify migration, restore, tenant auditing, and concurrent settings saves on real PostgreSQL. The client repair passed 154 focused local tests. [The updated draft’s backend checks](https://github.com/woodkill00/base2/actions/runs/46645394982) passed, including the PostgreSQL 16 restore into a separate database. Reverify on the final merge candidate.
- [ ] Fix and run native browser checks. [The latest exact draft’s native run](https://github.com/woodkill00/base2/actions/runs/46645394914) found differences in Workspace, forced-color media/operations and Volcano comparisons. Validate actual behavior and independently review the source-bound current screenshots before changing any references. [Its security retry](https://github.com/woodkill00/base2/actions/runs/46645395002) passed the native container and isolation steps, but the same 13 inherited severity scores still block release.
- [ ] Keep [#90](https://github.com/woodkill00/base2/pull/90) stacked while it depends on the #89 settings foundation. Once #89 is verified on main, update #90 without rewriting history, retarget to main, run all applicable checks, merge with review history intact, and verify the resulting main commit.
