# Offline candidate, not installed
Use only a protected-base code revision and an ephemeral Ubuntu 24.04 runner. No
PR workflow/artifact should provide the privileged wrapper or input location.
The setup owner installs two root-owned mode 0755/0644 files respectively at
/var/lib/base2-release-tools/bin/media-native-launcher and media-native-guard.cjs,
seals the pinned setup-node 24.20.0 toolchain under /var/lib/base2-release-tools/node,
and installs the exact Chrome DEB as root-owned read-only chrome.deb in that
prefix after checking HTTPS status, version 159.0.8154.58-1, amd64, 151925020 bytes,
and SHA256 5ab9d93f3a84a2b1d9b5f40ef0561a5f67a242c073988054654f97ba2fa98e9a.
Use official versioned Google CDN package pinned from the signed repository index
evidence, not a mutable Stable URL. Have a protected empty /opt/google directory
if it is not pre-existing, as the private read-only mount point. Keep existing
stock AppArmor policy. Only enable BASE2_MEDIA_NATIVE_RUNNER_REQUIRED=1 once this
trusted root setup is deployed. Never grant a new generic sudo rule to a PC or
self-hosted runner. Existing disposable GitHub runner privilege does not make
candidate code trusted. No repo code is called before dropping UID/GID.
The release's Playwright install and pinned font remain in normal setup. Actual
runner-image/reference admission is independent and must remain fail-closed.

Protected source qualification
-----------------------------
The early release CI step tests the staging guard but does not install or enable
the launcher. The staging guard receives an exact authorized base commit from
protected workflow configuration. It refuses floating refs, tree objects and
unreviewed file modes, and extracts only the launcher and guard blobs, without
using working tree bytes. The private receipt binds the base commit and both
SHA-256 values. It is stage evidence, not sandbox qualification or approval.

Do not consume a proposal receipt or a candidate-selected base SHA as
authorization. Do not install by treating an unprivileged staging directory
as trusted: perform the final payload and ancestry checks from the protected
workflow before executing any candidate code, in the ephemeral worker only.
Keep the required Media switch off until that workflow actually attests launcher,
browser sandbox, and the same-worker reference selection.

The offline installer is create-only and fails closed on existing installation.
It accepts only canonical files whose complete path is root-owned and not
group/world writable. Fetch and authenticate inputs into a protected worker-only
directory before running checkout-controlled code. The Node archive checksum is
pinned to the official v24.20.0 Linux x64 distribution; Chrome uses the separate
previously signed pin. The installer records stage-specific failures and does
not change the stock host browser, AppArmor, or the user's PC. Neither the
installer nor the trusted staging switch is enabled in required CI yet.
