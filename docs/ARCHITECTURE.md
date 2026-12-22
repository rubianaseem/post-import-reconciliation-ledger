# Architecture and Data Contracts

## Pipeline

```
approved_plan.json (or slice 4 release folder)
+ pre_import_crm.csv
+ post_import_crm.csv
+ import_job_results.csv (HubSpot / SF Bulk API 2.0 style)
+ property_history.csv
+ export_manifest.json
        |
        v
[pir/ingest.py]  hash verify, BOM/email/date norm, dead letters, freshness gate
        |
        v
[pir/reconcile.py]  idempotency dedupe -> plan/timing checks -> field diffs
                    -> OOB history sorting -> 14-day restore cutoff
                    -> incidents + remediation proposals + review queue
        |
        v
[pir/pipeline.py]  packet.json, packet.md, review_queue.csv, audit.jsonl
        |
        v  (separate CLI commands)
[pir/approval.py]  named-human decisions + full SHA-256 + ack-items + TTL
        |
        v
[pir/release.py]   local JSON, formula-safe CSV rollback plan, markdown summary
```

## Status labels

| Component | Status |
|---|---|
| Standalone reconciliation & rollback planner | Implemented, tested locally (synthetic) |
| Slice 4 release folder verifier (`review_bundle4.json`, `trace4.jsonl`) | Implemented, tested against real demo output |
| Named-human SHA-256 approval & hash-chained audit | Implemented, tested locally |
| Live HubSpot / Salesforce API connectors | Designed only (not implemented) |
| Production use | No |

## Key data contracts

- **`approved_plan.json`**: `import_id`, `approved`, `approved_by`, `approved_at`, `expires_at`, `expected_plan_sha256`, `rows[]`, `removed_rows[]`.
- **`import_job_results.csv`**: `row_id,email,record_id,status,applied_at,plan_sha256,error_code,error_message,idempotency_key,secondary_email_match`.
- **`property_history.csv`**: `history_id,record_id,field,old_value,new_value,changed_by,changed_at,source`.
- **`export_manifest.json`**: UTC timestamps for all 5 exports plus `reconciled_at` and `max_export_age_hours`.
- **Release outputs** (local only): `reconciliation_<id>.json`, `rollback_plan_<id>.csv`, `review_summary_<id>.md`.

## Privacy and secret handling

- Synthetic `.example` domains only; no customer or employer data.
- No live tokens, API keys, or CRM credentials are loaded.
- Free text (`error_message`, `crm_note`) is excluded from rule logic and CSV formula cells are escaped with a leading apostrophe.
