# Same-job exact-image scanner transport diagnostic
Not a build, approval, Security or release gate. Outside the API Docker build
context. This tests the fixed sealed-file experiment only via read-only
binds, never as the normal runner or an alternative in product. The standard
MediaInfo jobs still test the scanner baked into the production image.

Run only from the already active test/mediainfo push Security job using its
production Config ID and verified acceptance lineage. Existing fresh data
must already be signature-verified, tied to the workflow lease, and frozen.
Embedded DB hashes match the production Dockerfile's signed pins; embedded
serial is observed from those bytes. Fresh serial remains independently
required from existing same-run definitions admission and checked on wall
clock. Do not interchange snapshots or count a diagnostic pass as release
credit. The two contexts run sequentially, up to 125 seconds each, after the
standard inspector/HTTP validation and before signed definitions cleanup.
Keep only allowlisted JSON. No logs, media bytes, image export, DBs, tokens,
credentials, approvals, alternate scanner or policy waiver are retained.
