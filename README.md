# Post-Import Reconciliation Ledger

**Checks what the CRM stored after an approved import: silent overwrites, opt-out and lifecycle regressions, blank wipes, duplicates, removed rows that still landed, out-of-band rep edits and the 14-day restore cutoff, then builds a hash-bound rollback proposal for a named human to approve.**

Built by Rubia Naseem, GTM Engineer (12+ yrs CRM/RevOps, HubSpot & Salesforce).

Slice 5 of my Marketing Operations flagship (F2).

## The problem

My first four F2 slices stop when an import plan is approved and applied locally. They do not check what landed afterwards. HubSpot warns that files over 1,000 rows may retain unresolved errors and created/updated counts can differ from input rows when secondary emails merge ([HubSpot KB, updated 22 Dec 2026](https://knowledge.hubspot.com/import-and-export/troubleshoot-import-errors)). HubSpot's native restore is Super Admin only, covers 14 days, handles one change type at a time, and exports a CSV summary ([HubSpot KB, updated 16 Nov 2026](https://knowledge.hubspot.com/object-settings/restore-crm-changes)). Salesforce Bulk API 2.0 splits results into `successfulResults/` and `failedResults/` CSVs ([Salesforce Developers](https://developer.salesforce.com/docs/atlas.en-us.api_asynch.meta/api_asynch/get_job_successful_results.htm)).

On X, @backa_ai described an import overwriting the wrong column on 2,318 contacts ([post](https://x.com/backa_ai/status/2134378985865826481)), @HeadachelessAI noted "Successful imports != reliable data" ([post](https://x.com/HeadachelessAI/status/2133209921181069729)), and @ExactWorkCA flagged secondary-email matching risks ([post](https://x.com/ExactWorkCA/status/2135391569897209929)).

## What it does

- **Verifies the approved plan**: checks `approved_plan.json` by SHA-256, or reads a slice 4 release folder (`review_bundle4.json`, `approval4.json`, `apply_result.json`, `rollback_bundle.json` and hash-chained `trace4.jsonl`).
- **Detects execution errors**: unapproved runs, mismatched plan hashes, applies before approval or after expiry, removed rows imported anyway, unplanned records, failed/unprocessed rows, and duplicates (ignoring replayed idempotency keys).
- **Catches silent corruption**: opt-out regressions (sticky restore proposed immediately), lifecycle regressions, blank wipes, swapped-column overwrites, and secondary-email mutations.
- **Protects newer edits and restore limits**: sorts property history so out-of-band rep or workflow edits are held for manual merge, and switches proposals past 14 days to `export_reimport_remediation`.
- **Requires hash-bound approval**: release writes local files only, with CSV formula escaping.

## Where each step runs

1. **GitHub** stores the code, config, synthetic samples, vendored slice 4 and locked eval set.
2. **Your terminal** runs the demo and `agent.py` on exported files. No API key is needed.
3. **You** read `packet.md`, decide every review item, and approve the packet SHA-256 as a named human.
4. **The reviewed output** is a local JSON ledger, CSV rollback plan and markdown summary. Applying changes in HubSpot or Salesforce is a separate human step. No CRM writes, deletes or sends happen here.

## Guardrails and human in the loop

- Approval requires a named human in `config/approvers.json`, the full SHA-256 of `packet.json`, and the exact review item count. Agent and service identities are refused. No auto-approve flag exists.
- Stale, missing or future exports, unapproved runs, plan hash mismatches, and invalid slice 4 traces block approval.
- Planning, decisions, approval and release are separate commands. Free text is data only; audit logs are hash-chained.

## Quick start

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt        # standard library only
python run_demo.py                     # end-to-end sample run
python run_evals.py                    # dev, locked held-out, adversarial
python -m evals.failure_suite          # 36 failure and security checks
python -m unittest discover -s tests -t .
```

## Example output (synthetic sample)

```
import_id: 2026-12-london-summit
planned=6 removed=1 accepted=8 replays_ignored=1 dead_letters=0
| HS-102 | OPT_OUT_REGRESSION | email_opt_out |
| HS-103 | LIFECYCLE_STAGE_REGRESSION | lifecyclestage |
| HS-104 | BLANK_OVERWROTE_VALUE | company |
| HS-106 | OUT_OF_BAND_EDIT_CONFLICT | owner_id |
| HS-107 | REMOVED_ROW_IMPORTED |  |
| HS-105A,HS-105B | DUPLICATE_RECORD_CREATED |  |
approval refused: 'claude-agent' is an agent, model or service identity and can never approve
released: outputs/demo/released/reconciliation_2026-12-london-summit.json (approved proposals: 5, rejected: 1)
audit trace: OK (9 entries, ok)
```

## Measured (`python run_evals.py`, synthetic, author-labelled)

- Held-out (24 cases, hash-locked before `pir/` existed): exact 24/24, blockers 24/24. Silent corruptions missed 0/8 (count check 8/8). Integrity missed 0/6 (count check 4/6, naive 6/6). Out-of-band edits clobbered 0 vs naive 2. False duplicates on replay 0 vs naive 1. Stale/bad plans accepted 0/4 (baselines 4/4). Review items: 20.
- Dev 20/20, adversarial 10/10, failure suite 36/36, unit tests 15/15.
- Run 1 caught a job-row hash-blocker gap; fixed and disclosed in [docs/EVALUATION.md](docs/EVALUATION.md).

## How this runs today (and what production would add)

Today it runs locally on synthetic exports and a vendored slice 4 folder using the Python standard library. Production would add read-only HubSpot/Salesforce API clients, scheduled runs, ticketing approvals, and real labelled incidents. See [docs/DETAILS.md](docs/DETAILS.md).

## More

[SETUP.md](SETUP.md) | [Walkthrough](docs/WALKTHROUGH.md) | [Architecture](docs/ARCHITECTURE.md) | [Policy](docs/POLICY.md) | [Evaluation](docs/EVALUATION.md) | [Failure modes](docs/FAILURES.md) | [Details](docs/DETAILS.md) | [Sources](docs/SOURCES.md)

Earlier F2: [slice 1](https://github.com/rubianaseem/crm-change-control-plane), [slice 2](https://github.com/rubianaseem/crm-import-failclosed-gate), [slice 3](https://github.com/rubianaseem/recurring-crm-import-guard), [slice 4](https://github.com/rubianaseem/lead-aware-import-guard) (vendored). Precedents: [signal-assignment-ledger](https://github.com/rubianaseem/signal-assignment-ledger), [forecast-submission-change-ledger](https://github.com/rubianaseem/forecast-submission-change-ledger), [post-send-reconciliation-ledger](https://github.com/rubianaseem/post-send-reconciliation-ledger). Original inspiration, reference only: https://lnkd.in/p/eJhCh6P5
