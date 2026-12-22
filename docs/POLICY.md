# Reconciliation Policy

Version 1.0 (configured in `config/policy.json` and `config/approvers.json`).

## Incident codes

| Code | Severity | Meaning |
|---|---|---|
| `PLAN_HASH_MISMATCH` | critical | Plan file or job row hash does not match approved SHA-256 (also blocks approval) |
| `UNAPPROVED_IMPORT_RUN` | critical | Import ran with `approved=false` (also blocks approval) |
| `IMPORT_BEFORE_APPROVAL` | critical | Row applied earlier than `approved_at` |
| `IMPORT_AFTER_APPROVAL_EXPIRY` | critical | Row applied later than `expires_at` |
| `REMOVED_ROW_IMPORTED` | critical | Row removed/held before apply still landed in CRM |
| `OPT_OUT_REGRESSION` | critical | `email_opt_out` flipped from true/yes/opted_out to false/blank |
| `LIFECYCLE_STAGE_REGRESSION` | high | `lifecyclestage` moved backwards (for example `customer` to `lead`) |
| `BLANK_OVERWROTE_VALUE` | high | Non-empty pre-import field became blank |
| `UNEXPECTED_FIELD_OVERWRITE` | high | Field changed to a value outside the approved plan |
| `SECONDARY_EMAIL_OVERWRITE` | high | Secondary-email match mutated an existing record |
| `OUT_OF_BAND_EDIT_CONFLICT` | high | Non-import user/workflow modified a field after import |
| `DUPLICATE_RECORD_CREATED` | high | Multiple distinct `record_id` values created for one normalized email |
| `UNPLANNED_RECORD_TOUCHED` | high | Import modified or created a record absent from the approved plan |
| `RESTORE_WINDOW_EXPIRED` | high | Import is older than 14 days (HubSpot native restore cutoff) |
| `IMPORT_ROW_FAILED` | medium | Job result reported `failed` |
| `IMPORT_ROW_UNPROCESSED` | medium | Job result reported `unprocessed` |
| `APPROVED_ROW_NOT_IMPORTED` | medium | Approved row missing from job results |

## Precedence rules

1. **Idempotency replay**: duplicate job rows sharing a non-empty `idempotency_key` are ignored as replays; blank keys never deduplicate.
2. **Sticky opt-out**: `OPT_OUT_REGRESSION` always proposes `restore_opt_out_immediately`, even if another field on the same record has an out-of-band edit conflict.
3. **Protect human edits**: any field edited out-of-band after `applied_at` proposes `hold_for_manual_merge` rather than blind rollback.
4. **14-day native restore cutoff**: non-opt-out restorations on imports older than 14 days switch from `restore_field_value` to `export_reimport_remediation`.
5. **Approval blockers**: `STALE_EXPORT`, `MISSING_EXPORT_TIME`, `FUTURE_EXPORT_TIME`, `PLAN_HASH_MISMATCH`, `UNAPPROVED_IMPORT_RUN`, and `SLICE4_TRACE_INVALID` fail closed and block approval.
