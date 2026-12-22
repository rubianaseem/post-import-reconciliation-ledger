# Data contracts

All data in this repo is synthetic.

## Inputs

| input | format | notes |
|---|---|---|
| export CSV | header row plus rows; a leading `#` comment line is allowed | `sample_import_event_export.csv`, `sample_import_revenue_bands.csv` |
| Salesforce records | CSV `object,Email,HasOptedOutOfEmail,IsConverted` | split by object; the fixture answers `FROM Contact` and `FROM Lead` separately |
| inclusion list | CSV `email` | HubSpot records in the Salesforce inclusion segment |
| dependencies | JSON list of `{id, type: workflow/list/report, name, references: [{property, values}]}` | served by the mock connector |
| sandbox | slice 1 sandbox JSON | local copy of the CRM |

## Reads (slice 4)

| read | endpoint on the fixture | accepted verdicts |
|---|---|---|
| sf_contact | `GET /services/data/v59.0/query?q=SELECT ... FROM Contact` (slice 3 connector, vendored) | OK, OK_RESUMED |
| sf_lead | `GET /services/data/v59.0/query?q=SELECT Id, Email, HasOptedOutOfEmail, IsConverted, SystemModstamp FROM Lead ...` | OK, OK_RESUMED |
| hs_memberships, hs_contacts | HubSpot list memberships and contact index (slice 3 connectors) | OK, OK_RESUMED |
| dependencies | `GET /automation/v4/flows`, `GET /automation/v4/flows/{id}`, `GET /mock/v1/lists`, `GET /crm/v3/lists/{id}?includeFilters=true`, `GET /mock/v1/reports` | OK |

Refusal verdicts: FETCH_FAILED, STALE_SERVER_DATE, FUTURE_TIMESTAMP, SYNC_FIELD_MISSING, SNAPSHOT_DRIFT, TRUNCATED_SUSPECT.

## Run folder outputs

| file | content |
|---|---|
| `manifest4.json` | run id, tier, review items, rows in plan, slice 3 run folder |
| `connector_evidence4.json` | verdict, records, requests, sleeps and detail per slice 4 read |
| `coverage_plan.json` | whether coverage was verified, why not, counts of Lead and Contact records |
| `numeric_profile.json` | held number-property columns with strict fit and example values |
| `mapping4.json` | slice 2 mapping with numeric-profile holds applied |
| `dependencies.json` | dependency read verdict, source ids, ids new since the local file, missing at source |
| `findings4.json` | slice 4 findings |
| `diff4.json` | ops to apply, approved rows, held rows, held numeric columns |
| `review_queue4.csv` | slice 2, slice 3 and slice 4 review items; emails masked |
| `review_packet4.md` | human review packet |
| `review_bundle4.json` | SHA-256 of reviewed files and of `lig/`, `config/`, vendored `rig/` and `vendor/VENDOR.sha256` |
| `approval4.json` | approver, bundle hash, approved and expiry time |
| `apply_evidence.json`, `apply_result.json` | apply-time reads and the result (DONE or HELD_UNVERIFIED, removed rows) |
| `trace4.jsonl` | hash-chained audit log |

## Finding codes added by slice 4

| code | severity | effect |
|---|---|---|
| COVERAGE_OPTOUT_NOT_SYNCED | high | row held (from vendored coverage check, now fed Lead and Contact) |
| COVERAGE_UNVERIFIED | high | every row held |
| NUMERIC_PROFILE_NOT_STRICT | medium | column not imported, review item |
| DEPENDENCY_NEW_SINCE_LOCAL_FILE | medium | review item |
| DEPENDENCY_MISSING_AT_SOURCE | low | listed in `dependencies.json` |
| DEPENDENCIES_UNVERIFIED | blocker | plan blocked |
