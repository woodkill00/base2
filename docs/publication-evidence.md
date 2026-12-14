# Publication evidence

## Normal draft repair

The WSL entry point runs the stock draft repair CLI with a push observer.
Its explicit --apply path records the Git push intent, confirmed
process start, original exit or launch failure and first error as compact JSON
on stderr. Preserve that stream using the trusted caller. The draft checks,
single ordinary branch update and later workflow checks retain their original
semantics. A failed receipt blocks advancement. A CLI exit 2 may wrap a different
Git exit. Read the step record before deciding what happened.

The fixed diagnostic is separate. It cannot update draft PRs. No ordinary PR or
CI job calls its live path. Repo guards run the offline tests beside the existing
repair regression tests. To exercise just the checks from a trusted checkout use
`python3 -I -B .github/tools/publication/test_publication.py` and
`python3 -B -m unittest discover -s scripts/python -p test_pr_ci_repair.py`.
No credentials or network are needed.

## Default WSL workflow

Use a trusted, user-owned Linux checkout inside Ubuntu-24.04 as a non-root
user. Run the project's existing build and test commands there, including
the two guard commands above. Use `python3 -I -B .github/tools/publication/publication_repair.py` for ordinary
draft repair under its existing approval rules. No Windows Python or
PowerShell script is required. Keep existing host policies unchanged.

From the repository root run the offline check with

```bash
/usr/bin/python3 -I -B .github/tools/publication/publication_wsl.py
```

In the standalone handoff use the same command with just publication_wsl.py
in the extracted directory. Verify SHA256SUMS before running. Keep the four
files together, unmodified and writable only by the owner. Use a private
Linux home outside the checkout. The fixture reserves an exclusive directory
under ~/.base2-replay/ per case. Keep those receipts separate from production.
Each sequence starts with command-not-started and records exact inert argv.
The Linux child simulates lookup 2 and a workflow permission refusal with
exit 1. A second local child exits 1 silently. The last launch fails before
process creation and has null exit. Require all three cases and replayPassed
true with overall exit 0. No Git command, network, grant or app is used.

An optional external caller may use wsl.exe --distribution Ubuntu-24.04
--exec /usr/bin/python3 -I -B followed by the absolute Linux script path as
one argument. Record intent before starting the bridge and keep its own
exit or launch error separately. Without matching Linux evidence report
the WSL outcome unknown. Inside the fixture, bridge fields refer only to
the Linux child. The caller must report failures before Python starts.
The historical PowerShell and Windows Python helpers are optional.

### File handoff and launch evidence

Use the reviewed checkout directly. The Linux command above reads its three
pinned siblings from the same directory. No Library transfer is needed.
Only use a separate handoff when the reviewed checkout is unavailable.

1. Record **RECEIVED** only when the destination has the actual local bytes.
   A sidebar entry, queued transfer, filename or link alone leaves receipt
   unconfirmed. If no supported transfer is available, stop.
2. Record **VERIFIED** only after checking the independently supplied file
   SHA-256, reviewed commit and tree, exact file set and each decoded hash.
   For the V6 text handoff, require at most 65,536 bytes. Hash the payload
   object as compact sorted-key ASCII JSON without a newline. Compare with
   both the separate reviewed digest and the envelope's payload_sha256.
   Reject duplicate keys, invalid Base64, extra names and partial inputs.
   Only materialize publication_wsl.py, publication_replay.py,
   publication_supervisor.py and publication_launcher.py in an empty
   private directory. Verify the written files again. Never execute JSON.
3. Keep execution **NOT STARTED** with null process exit through both steps.
   On a missing file or mismatch record the first failed step and stop.
   Only after verification may the caller start the fixed offline command
   without arguments. Record the actual process start and exit separately.
   A lost bridge receipt leaves execution unknown. Check the ledger before
   considering any retry. No handoff authorizes publication.

### Bounded private transport

Prefer the same checkout. If transfer is necessary, use an approved private
file transfer and verify the received bytes. A queued item or visible link
alone leaves execution NOT STARTED. Never bypass a denied transfer. Only use
numbered text when the private channel is authorized for that content and
can carry each piece intact. Avoid sending the whole payload in one message.

Before sending, independently record the exact original byte count and
SHA-256, compressed SHA-256 and complete transport file SHA-256. Use a
single gzip member with empty filename, level 9 and mtime 0, then standard
Base64. The transport is ASCII JSON Lines with sorted keys, compact
separators and a final LF. Its header has count, width (6000), raw, gzip
and base64. Each of the last three has bytes and sha256. Following lines
have index (one-based), total, data, bytes and sha256 for each Base64
piece. Keep each line within 6500 characters, including LF. Reassemble
in received order without sorting or padding. Stop on any missing, extra,
reordered or altered piece. The raw limit is 65536 bytes.

Use an independently trusted checkout to check the transport with the
previously recorded values. Never take the expected hashes from the input.

```bash
/usr/bin/python3 -I -B .github/tools/publication/publication_handoff.py "$file" "$transport_sha256" "$original_bytes" "$original_sha256"
```

The validator checks framing and the entire encoded file before decoding.
It checks compressed and original bytes before any source interpretation.
Exit 2 blocks the handoff. Exit 0 verifies transport only. Both leave the
replay NOT STARTED with a null child exit. Continue with the separate
source checks above. The validator never unpacks files or runs a child.

## Separate future publication boundary

The offline replay above is the only immediate action. Neither this guide
nor the expired schema grants authority. Do not publish the logging patch
as part of the diagnostic branch. Never reuse a prior grant, even after a
silent outcome or missing ref. The approving coordinator must resolve prior
outcomes and issue fresh, explicit authority for a single immutable attempt.

The existing Linux publication_supervisor.py is the WSL supervisor for
the separate diagnostic path. It uses fixed Python argv and writes before.json
before launching the pinned child, then records the original child exit,
first issue and storage status under attempts/. Invoke only through an
independently authorized WSL operator with the reviewed private layout.
The normal replay accepts no approval arguments. No production grant is
included. If the supervisor itself cannot start, the initiating task must
retain its command-not-started event. Do not infer an inner failure.

The live design uses Ubuntu-24.04 WSL only. The trusted non-root account must have
its canonical /home/<user> directory and existing private directory
/home/<user>/.base2-publication with a persistent attempts subdirectory.
Both must be owner-only 0700 and writable. Require ordinary local Linux
storage, owner control, no symlinks, junctions, bind mounts, additional ACLs
or group/other writes. The two reviewed publisher files and authority.json
must be owner-only regular files (0600, one link). The isolated source/
checkout with a real .git directory is a sibling of attempts/, never the
ledger. Replacing the checkout must not reset the ledger. Confirm this is
inside the user-approved workspace before use. Stop on any uncertainty.

Independently confirm canonical HTTPS origin, operator-controlled Git config,
no URL rewrites, mirrors or hooks with other side effects, and matching
woodkill00 Git and GitHub CLI identities. API identity alone does not prove
the authenticated Git actor. The host must separately authenticate the operator
and approval digest. A hash is not a signature. The fixed reviewed intent
uses exactly this sorted, compact ASCII JSON plus one LF. This example is
expired and must never be activated for a replay.

```json
{"action":"authorize-one-creation-push","actor":"woodkill00","attempt":"AP-00000000000000000000000000000000","blob":"7363b4c852fc69095795105d4d80935a2fe68c75","expires":0,"origin":"https://github.com/woodkill00/base2.git","parent":"cfd6829656bd519f0543d9d7ae34b723abba50f7","ref":"refs/heads/diag/media-339eb1c049e4-once","sha":"24a26db83e012af3522cf4bd729e13d5d475af7b","transportActorConfirmed":"woodkill00","tree":"23692ea1eadeb696c71b8a7278a58bd3de3be66f"}
```

A genuine grant replaces only attempt (AP- and 32 fresh lowercase hex digits)
and expires (integer UTC epoch seconds strictly in the future and within 900
seconds). The independently conveyed digest binds the bytes. The ledger uses
exclusive attempt, claimed and push-once reservations. The supervisor validates
before launching, the inner adapter checks again immediately before creation.
Never move or delete the ledger to retry. Consume the intent even on failure.

Only an empty stdout and stderr with exit 2 from the exact ref lookup admits
creation. Exit 0 means the ref exists. Other exits block. One explicit refspec
uses an empty expected-old lease for that exact ref, equivalent to checking
for the zero old object ID. It cannot replace an existing tip, including a
fast-forward. There is no unconditional force, wildcard or leading plus.
An up-to-date outcome is not creation. Require a new-branch porcelain line,
then observe the exact ref and first-attempt push run once. Missing visibility
requires independent read-only reconciliation, never repetition.

The issue field contains an allowlisted diagnostic ID, cause, sourceClass,
and per-stream availability. No raw excerpts are stored. Unknown output is
withheld, distinct from silent failure and unavailable capture. Stage exit,
outer exit and storage errors remain separate. GitHub workflow scope and rule
denials, connectivity, authentication, timeouts and launcher errors are tested.

## Schema version 1

The common stage has stage, command, at (UTC), state, exit (integer or null),
optional errno, elapsed ms in ms, and stdout/stderr diagnostic labels. The first
failure has stage, reason and exit. Diagnostic attempt IDs have an AP- prefix and 32 hex digits.
Draft pushes emit JSON lines. For the diagnostic, preserve attempts/<attempt>/
before.json, bridge.json, inner.json and summary.json. Recovery files are
emergency.json and fallback.json. Do not confuse the claimed or push-once
reservation with a process launch. Intent-only or an interrupted bridge is
inconclusive. Invoked means the child process was created. A rejection label
describes observed output. The wrapper retains no raw streams or arbitrary
paths. Each stream is drained and bounded at 32 KiB plus an overflow sentinel.
Timeout has a null observed exit. A bridge exit, process exit, storage failure
and verification failure remain distinct. Files on one volume can fail together.
Keep the independent safe stderr summary. If a timeout or runner loss leaves
descendants uncertain, check the remote and original process before any decision.

## Inventory and boundaries at main 2f5b2264712157728b94b77cedf2329296f7c18d

- scripts/bash/pr-ci-repair.sh and scripts/powershell/pr-ci-repair.ps1 enter
  the stock draft publisher directly and bypass the observer. Only the WSL
  command above records the push. Earlier
  recipe, API, commit and shell startup errors retain their original handling.
- The 19 workflow definitions do not themselves issue this branch push.
  ci-repo-guards.yml runs tests only. Its job receipt and the other CI,
  release and visual evidence systems remain separate. pr-ci-diagnostics.yml
  observes existing runs. It cannot see a launch that produced no run.
- digital_ocean/scripts/python/provider_lease.py lines 406 and 427 create
  and remove refs on the isolated lease remote through orchestrate_deploy.py
  and droplet_lookup.py. These need their own ownership and cleanup rules.
  The deploy.ps1 reminder is not a publisher. .github/tools/test_required_complete_gate.py
  lines 175 and 193 use test repositories only.
- docs/RELEASE.md line 11 describes manual tag publication. Git CLI, GUI,
  editor, API and other external publishers remain outside this wrapper.
  .git-hooks/pre-commit is not a publication guard. Chromatic, artifact uploads
  and deployment tools are separate sinks.
- This inventory covers static public-main operator source and workflow text.
  Dynamic or external publishers and environment-specific entry points cannot
  be ruled out. No global Git hook is installed. No manifest, visual rules or
  reference bytes change. Tracked script changes may affect dependency
  fingerprints and must pass the ordinary review and release controls.
