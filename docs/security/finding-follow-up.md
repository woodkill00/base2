# Security findings: review and replay

Use this page to track security findings without changing package versions,
silencing reports, or changing a release gate. The original scanner output
is the source of truth for what was reported. An exception verdict and a raw
scan verdict are separate.

| Scope | Evidence to review | Next action |
| --- | --- | --- |
| Media inspector: libaom and libssh | Grype JSON and exact package attribution in the security workflow's `sbom` artifact; related upstream release evidence | Replay the exact enriched SBOM when the Grype database changes. Keep all raw matches. If they disappear, review the feed change and verify the normal gate with any temporary exception removed. |
| Dependencies in other security jobs | Raw job evidence, exact package/lockfile and advisory from the scanner | Check the vendor's fixed version and why the dependency is installed. Try a forward upgrade, safe removal, or supported alternative in a separate branch; run the affected regression and normal security gate. |
| Missing or contradictory evidence | Run receipt, scanner stderr, artifact hash and source/image identity | Recover the original evidence or repeat only the missing phase. Never classify a missing result as clear. |

For a new finding, record the component and exact installed version, advisory,
scanner/feed version, source and image ID, evidence link, verified upstream
status, proposed remedy, validation result, and the next review date/owner.
Keep raw artifacts in their existing evidence location, not in source control.

## Recheck the inspector without rebuilding

Download the `sbom` artifact from the exact security run you want to
recheck. Extract its `media-inspector-sbom.cdx.json`,
`media-inspector-grype.json`, and `media-inspector-grype.attribution.json`.
Use the same Linux amd64 Grype 0.121.0 executable pinned by the inspector
workflow. Use the database archive and SHA-256 published in the official
[Anchore database manifest](https://grype.anchore.io/databases/v6/latest.json).
Save the inputs locally. The replay imports the archive into a fresh
database cache and does not auto-update.

```sh
python3 .github/tools/grype_followup.py \
  --grype ./grype \
  --db-archive ./vulnerability-db.tar.zst \
  --db-sha256 OFFICIAL_ARCHIVE_SHA256 \
  --sbom ./media-inspector-sbom.cdx.json \
  --baseline ./media-inspector-grype.json \
  --attribution ./media-inspector-grype.attribution.json \
  --output ./inspector-rescan-001
```

The output directory must be new. Python 3.11+ is required. The command
uses the unchanged high threshold, clears inherited Grype settings, rejects
filtered results, and checks the input hashes. It writes `raw-scan.json`,
scanner stderr and the import log unchanged, plus:

- `findings.json`: still reported, changed, newly reported, and no longer
  reported, including non-blocking matches.
- `receipt.json`: source and image IDs, hashes, database versions, exit codes,
  counts, and the strict result.

Exit code 0 means the strict replay is clear; 2 means findings still block
it; 1 means evidence or execution failed. “No longer reported” is not proof
an application was fixed. Confirm the cause before removing an exception.
For an actual dependency change, build a new candidate and validate its
own SBOM, targeted tests, full release gate, and then main. This command
does not merge, deploy, suppress findings, or alter the release rules.
