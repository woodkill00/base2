# Adjacent Chromium evidence launcher (candidate; not installed)
Install from a reviewed protected commit only. Never change the original Media
launcher allowlist, installer, guard, expected command, or private endpoint.
Install the launcher (root 0755), guard and plan (root 0644) under
`/var/lib/base2-adjacent-tools/bin` with a fully root-owned path. This reuses
the separately verified `/var/lib/base2-release-tools/chrome.deb` and sealed
Node 24.20.0 installation as bytes, not the Media launcher or server. The Chrome
package is reverified before extraction; the live executable is rehashed.

The guard must import a protected Playwright Core 1.58.2 tree from
`/var/lib/base2-adjacent-tools/playwright-core`. Stage off the exact candidate
source, from `https://registry.npmjs.org/playwright-core/-/playwright-core-1.58.2.tgz`
with expected locked SHA512 SRI:
`sha512-yZkEtftgwS8CsfYo7nm0KE8jsvm6i/PTgVtB8DL726wNf6H2IMsDuxCpJj59KDaxCtSnrWan2AeDqM7JBaultg==`.
Use reviewed verified download + bounded safe regular-file extraction,
no lifecycle scripts, symlinks/hard links or writes to an already existing
destination; seal root ownership and remove write permissions for group/other.
Do not copy an unverified candidate node_modules tree into the protected prefix
or run candidate script/install hooks as root. Puppeting a local desktop is not
supported. This document is a prerequisite, not a deployed installer.

Only `--capture journeys`, `--capture volcano`, or `--capture workspace` is
accepted. Scope is Chromium only. Inside the separate private network the pinned
browser and Vite use loopback, Chromium must prove its actual renderer, candidate
logic runs non-root, and a zero exit without live renderer proof remains nonzero.
Do not route Firefox, WebKit, Operations, or the full required verdict here.
Non-Chromium remains its ordinary separately captured matching engine run after
explicitly unsetting any Chromium endpoint and headers. Native output is private
under the per-attempt `.artifacts/adjacent-native-chromium` directory.

Offline proof only. Retain old and new runtime preimages; even if source digest
is unchanged, Chrome build/environment differences require exact references.
