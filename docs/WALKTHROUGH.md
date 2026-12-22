# Walkthrough

Walk through the synthetic 7-row batch in `sample_inputs/` step by step.

1. Run `python run_demo.py`. It plans reconciliation for import `2026-12-london-summit`:
   - Row 1 (`HS-101`): clean update; its retried log line shares idempotency key `k-1` and is counted under `replays_ignored=1`, not as a duplicate.
   - Row 2 (`HS-102`): `email_opt_out` flipped from `true` to `false`. Flagged `OPT_OUT_REGRESSION` with critical `restore_opt_out_immediately`.
   - Row 3 (`HS-103`): `lifecyclestage` regressed `customer` to `lead`. Flagged `LIFECYCLE_STAGE_REGRESSION`.
   - Row 4 (`HS-104`): blank cell wiped `company="Quartz Systems"`. Flagged `BLANK_OVERWROTE_VALUE`.
   - Row 5 (`HS-105A`, `HS-105B`): two distinct records created for the same email with distinct idempotency keys. Flagged `DUPLICATE_RECORD_CREATED`.
   - Row 6 (`HS-106`): rep changed `owner_id` manually after the import (`property_history.csv`). Flagged `OUT_OF_BAND_EDIT_CONFLICT` and held for manual merge instead of blind rollback.
   - Row 7 (`HS-107`): row was removed before apply (`COVERAGE_OPTOUT_NOT_SYNCED`) yet landed in CRM. Flagged `REMOVED_ROW_IMPORTED`.
2. Open `outputs/demo/packet.md` and `outputs/demo/review_queue.csv` to inspect every incident and proposal.
3. The demo attempts approval as `claude-agent` and shows the refusal message.
4. It then records named-human decisions as `rubia` (approving 5 proposals and rejecting the out-of-band conflict auto-action), approves the full packet SHA-256, writes local release files under `outputs/demo/released/`, and verifies the 9-entry SHA-256 hash-chained audit trail (`audit.jsonl`).
