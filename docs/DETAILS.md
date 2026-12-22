# Details

## How this runs today (and what production would add)

| Part | Status |
|---|---|
| Standalone reconciliation & rollback planner | Implemented, tested locally on synthetic data |
| Slice 4 release folder verification (vendored `lead-aware-import-guard`) | Implemented, tested against real demo output |
| Hash-bound named-human approval & hash-chained audit | Implemented, tested locally |
| Live HubSpot / Salesforce API reads | Not integrated (local CSV/JSON exports only) |
| Model / LLM path | None in slice 5 (fully deterministic) |
| Production deployment | No |

Production would add OAuth read-only clients for HubSpot Imports/CRM/Property History and Salesforce Bulk API 2.0 job result endpoints, scheduled post-import reconciliation runs, signed approval records in a ticketing system, PII minimization/retention controls, and real labelled import incidents.

## API cost assumptions

The repository uses only the Python standard library and runs completely offline on local files. API and token cost is zero. No account or financial access is required.

## Stack-swap table

| Layer | Here | Production swap |
|---|---|---|
| Approved plan input | `approved_plan.json` or slice 4 folder | Signed change-ticket export / CI artifact |
| Job results | `import_job_results.csv` | Salesforce Bulk API 2.0 `successfulResults/` & `failedResults/` or HubSpot import summary |
| Pre/post CRM readback | Local CSV snapshots | Read-only warehouse replica or CRM search export |
| Property history | `property_history.csv` | HubSpot property history API or Salesforce Field History / Audit Trail |
| Approval store | `approval.json` | Jira / ServiceNow / signed GitHub environment approval |
| Rollback execution | Local CSV plan only | HubSpot Backup & Restore (within 14d, Super Admin) or reviewed manual re-import |

## Customise for your stack

- `config/policy.json`: edit `lifecycle_order`, `lifecycle_aliases`, `tracked_fields`, `max_export_age_hours`, and `hubspot_restore_window_days`.
- `config/approvers.json`: set your real named approvers, maximum tiers, and refused agent/service patterns.
- Replace `sample_inputs/` with your own anonymized exports; never commit real PII.
