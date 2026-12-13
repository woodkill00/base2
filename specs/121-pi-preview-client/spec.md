# Optional Pi preview client

Users configure an optional section of the existing root environment template and
invoke a dedicated command from a fresh checkout. Disabled operation has no remote
effects. Configuration never conveys authority or reveals unrelated secrets.
Missing enrollment or unsupported execution is explicitly blocked. Existing site
behavior, design and deployment defaults remain unchanged.

Acceptance: strict enablement, clear machine-readable status, no shell expansion,
no secret output, no automatic startup hooks, safe input handling and discoverable
paired shell entrypoints. An explicitly enrolled status request verifies coordinator access only and reports unknown preview state. Full live preview acceptance depends on OpenClaw Feature123's
approved installed transport and image-promotion integration; local tests cannot
substitute for it.

## Offline factory
Reject substituted site profiles, revisions, expired descriptors and changed
payloads without sending large archives through the Pi or granting execution.

The Base2 release owner can prepare a signed descriptor only for the approved Git commit, tree, site and exact archive. A copied commit header alone must not authorize other bytes.
