# Required adjacent Chromium launcher candidate (offline only)
This is not the full adjacent suite aggregator. It is a fixed Chromium child:
`/var/lib/base2-adjacent-tools/bin/required-adjacent-chromium-launcher --require <suite>`.
Only journeys, volcano, workspace are accepted. No diagnostic capture flag,
test grep, arbitrary command, snapshot writes or Firefox/WebKit endpoint.

Protected caller supplies BASE2_REQUIRED_SOURCE_COMMIT/TREE from the exact
authorized checkout, and BASE2_REQUIRED_BUDGET_SECONDS (45–360/300/420 per suite,
with aggregate teardown margin). Verify clean exact source, list all cases on
the normal config, verify known Chromium IDs and inventory digest (40/102/50),
and reverify source after native. The overall aggregator must supervise all
children with its own immutable absolute deadline and must not overlap common
Vite build/output paths. These files do not modify the manifest or dispatcher.

Install these three files only from pinned reviewed source, root-owned sealed
under /var/lib/base2-adjacent-tools/bin, launcher 0755 and JS 0644. Require the
already verified signed Chrome 159.0.8154.58-1 package and official pinned Node
24.20.0/npm 11.19.0 at /var/lib/base2-release-tools and the bounded independently
verified Playwright Core 1.58.2 root-owned package used by the adjacent
launcher's protected installer. Never import the candidate dependencies for
attestation. Candidate Playwright uses its existing locked package only as
unprivileged child. No host policy changes, AppArmor exemption changes, new
sudo grant, or inherited Media approval/endpoint are part of this candidate.

The launcher rejects other runner images/kernels, missing stock AppArmor
settings, unsafe binaries, incomplete inventories, and unverified source.
An isolated private loopback/net+mount then verifies the real signed binary
and a non-root sandboxed test renderer on the correct local suite page.
Zero requires a complete same-inventory reporter plus renderer; nonzero
native code retained, timeout 124, preflight/proof failure 2. Fresh per-attempt
private data under .artifacts/adjacent-required-chromium; public proof has
closed stage/source/inventory/browser/result fields only. Do not upload raw
browser output, traces, or endpoints into public job artifacts.

Not installed, hosted-qualified or natively run here. Freeze the actual
rendered gate candidate after root dispatch edits and propose new exact
Chrome 159 references only from that frozen native output.
