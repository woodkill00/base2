# Repair evidence ledger

## I01 — configuration lock drift (fixed)

Pre-commit rejected `.env.example` with `config:stale:.env.example` after the
intentional opt-in section addition. Regenerated with validate_surface_drift.py
--write and reviewed the diff: only that file's hash changed. Hook then passed.

## I02 — existing CI image-pin expectations (fixed, targeted verification required)

Full-tier run at source 0b188f162656994f0b4439de599bbe29a8a89586 failed ci-policy;
four prerequisites passed and eight downstream checks were blocked. Evidence:
`.artifacts/assurance-orchestrator/runs/00000000000000000064-421c0aa758904f78926910e9c4e52a6d/`.
The test expected old builder/production digests; merged d1b1ac3 already updated
both runtime pins in Feature120. Updated only those two exact test expectations.
No scanner suppression, runtime change, dynamic self-derived expectation or bypass.

## I03 — release evidence prerequisite (open)

Supported preflight reports missing exact-source-repetition-evidence. Full-tier
checks are not the complete release gate. Generate supported evidence on a frozen
candidate before release, never edit receipts or treat a blocked check as passed.

## I04 — private transport/live acceptance (open)

Pi enrollment, installed authenticated transport, local image promotion and actual
cross-project denial remain separate implementation/approval prerequisites. No new
chat may treat the public configuration command as a working deployment path.
