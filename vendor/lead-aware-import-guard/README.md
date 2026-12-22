# Lead-Aware Import Guard

**Checks a CRM import against Salesforce Lead and Contact opt-outs, re-checks them at apply time and only removes rows, holds revenue-band columns mapped to number properties, and reads workflow, list and report dependencies from the source instead of a local file.**

Built by Rubia Naseem, GTM Engineer (12+ yrs CRM/RevOps, HubSpot & Salesforce).

Slice 4 of my Marketing Operations flagship. It extends [recurring-crm-import-guard](https://github.com/rubianaseem/recurring-crm-import-guard) (slice 3), which is vendored unchanged and SHA-256 pinned.

## The problem

Slice 3 checked whether a Salesforce opt-out would reach HubSpot, but its Salesforce query reads the Contact object only. Salesforce keeps Email Opt Out on Leads too. HubSpot describes the sync as applying when "the Email Opt Out checkbox is selected on their Salesforce lead or contact record" ([HubSpot KB](https://knowledge.hubspot.com/integrations/sync-salesforce-leads-and-contacts-to-hubspot)). I found the same Contact-only gap in my send gate, [consent-coverage-send-gate](https://github.com/rubianaseem/consent-coverage-send-gate).

Slice 3 also applied an approved plan without looking at opt-outs again, counted any value containing a digit as a number when profiling columns, and read workflow, list and report dependencies from a local file.

A number property does not store text: HubSpot's import error "Could not parse number" means the record is imported but "the number property does not contain a value" ([HubSpot KB](https://knowledge.hubspot.com/import-and-export/troubleshoot-import-errors)).

## What it does

- Reads Salesforce Contact and Lead opt-outs, with retries, rate limits, resume and freshness checks, and holds rows whose Lead or Contact opt-out has not synced.
- At apply time, re-reads coverage and can only remove rows from the approved plan. Removals stay removed on resume and replay.
- Holds a column mapped to a number property when its values are mostly not strict numbers, such as revenue or headcount bands.
- Reads workflows, lists and reports through a mock read-only connector, reports dependencies that are new since the reviewed file, and blocks the plan if the read fails.
- Holds everything when a required read cannot be verified.

## Where each step runs

1. **GitHub** stores the code, config, synthetic samples and the hash-locked case set.
2. **Terminal or the Cursor terminal** runs `run_demo.py`, `agent.py`, the evals and the tests. No API key is needed.
3. **No model is used.** Every slice 4 decision is deterministic code.
4. **In HubSpot or Salesforce**, a person reads `review_packet4.md`, fixes held rows at source, and runs the import themselves.
5. **The code performs no CRM writes.** It reads a fixture server on 127.0.0.1 with GET only and writes local files and a sandbox JSON copy.

## Quick start

```bash
python3 -m venv .venv && source .venv/bin/activate
python run_demo.py
python run_evals.py
python -m evals4.failure_suite4
python -m unittest discover -s tests -t .
```

## Example output (run_demo.py, synthetic)

```
   event export: slice 3 as shipped plans rows [1, 2, 3, 4, 5, 7]; slice 4 plans rows [2, 3, 5, 7] (tier high)
2. approved as rubia; at apply a Salesforce Lead opted out -> apply DONE: rows applied [2, 3, 7], removed at apply {'5': 'COVERAGE_OPTOUT_NOT_SYNCED'}
3. apply with the Lead read failing (sf_lead FETCH_FAILED) -> HELD_UNVERIFIED, applied 0 ops
4. revenue bands: slice 3 mapping 'Annual revenue' -> annual_revenue (mapped), 'Company size' -> numemployees (mapped); slice 3 plans rows []
   slice 4 mapping 'Annual revenue' -> annual_revenue (held), 'Company size' -> numemployees (held); slice 4 plans rows []
```

## Guardrails and human in the loop

- A named human approves the full SHA-256 of the reviewed bundle, which covers the reviewed files, config, slice 4 source and the vendored coverage code. Agent and model identities are refused.
- The review-item count must be acknowledged. Approval expires after 24 hours. Any edit to reviewed files, config or code voids it. There is no auto-approve flag.
- Apply re-reads the live schema and refuses if it changed. Apply is idempotent and resumable, with rollback.
- Every slice 4 change only tightens: holds are added, never lifted by the tool.

## Measured results (held-out cases_v4, synthetic)

Hash-locked before any slice 4 code (`python run_evals.py`):

| | slice 3 | slice 3 + Lead | slice 4 |
|---|---|---|---|
| wrong mappings | 8 | - | 0 |
| must-hold rows imported at plan | 10/13 | 0/13 | 0/13 |
| must-hold rows applied | 11/14 | - | 0/14 |
| benign rows held at plan (coverage) | 0/19 | 0/19 | 0/19 |

Re-planning at apply time without a new approval added 1 row that was held at plan; slice 4 added 0. Dependencies: 4/4 new dependencies found (local file 0/4). Faults: 16/16 verdicts exact. The cost: review items rose from 74 to 83.

## More

- [SETUP.md](SETUP.md) | [Architecture](docs/ARCHITECTURE.md) | [Data contracts](docs/DATA_CONTRACTS.md) | [Evaluation](docs/EVALUATION.md) | [Failure modes](docs/FAILURES.md) | [Details](docs/DETAILS.md) | [Sources](docs/SOURCES.md)
- Earlier slices: [crm-change-control-plane](https://github.com/rubianaseem/crm-change-control-plane), [crm-import-failclosed-gate](https://github.com/rubianaseem/crm-import-failclosed-gate), [recurring-crm-import-guard](https://github.com/rubianaseem/recurring-crm-import-guard), and [consent-coverage-send-gate](https://github.com/rubianaseem/consent-coverage-send-gate)
