# Architecture and operator workflow

## Operator workflow

A marketing operations person receives an export (event platform, partner list, CRM report) and wants to import it into HubSpot without creating mailable records for people who opted out in Salesforce, without writing revenue bands into a number property, and without missing a workflow that now depends on a property being imported.

1. `python agent.py plan export.csv` reads the export and the sources through the local read-only fixture server and writes a run folder.
2. The person reads `review_packet4.md` and `review_queue4.csv`, fixes held rows at the source if needed, and approves the bundle hash as a named human.
3. Later, `python agent.py apply <run_dir>` re-reads the sources. It applies the approved rows to a local sandbox copy, minus any row that became unsafe. It never adds a row.
4. The person runs the real import themselves. This repo writes nothing to HubSpot or Salesforce.

## Diagram

```
 export CSV                          local fixture server (127.0.0.1, GET only, synthetic data)
     |                                 |  HubSpot properties, inclusion memberships, HubSpot contacts
     |                                 |  Salesforce Contact   Salesforce Lead   workflows, lists, reports
     v                                 v
 [1] slice 3 plan (vendored, unchanged): connectors -> mapping memory -> slice 2 fail-closed gate -> slice 3 holds
     |   slice 3 reads Salesforce FROM Contact only
     v
 [2] slice 4 reads: sf_contact, sf_lead, hs_memberships, hs_contacts, dependencies
     |        retries, 429 Retry-After, backoff, checkpoints, freshness, drift, truncation
     v
 [3] coverage with Lead + Contact (vendored rig/coverage.py)  -> hold rows whose Lead or Contact opt-out has not synced
 [4] stricter numeric profile                                -> hold a number-property column whose values are bands
 [5] dependency diff against the reviewed local file         -> report new workflows/lists/reports; block if unreadable
     |
     v
 [6] diff4.json (plan rows), review_queue4.csv, review_packet4.md, review_bundle4.json (SHA-256)
     |
     v
 [7] named human approves the bundle hash, acknowledges the review-item count, 24 h TTL
     |
     v
 [8] apply: verify approval -> re-read live schema -> re-read coverage and dependencies
     |        -> remove rows that became unsafe (sticky) -> never add -> sandbox apply (idempotent, resumable)
     v
 sandbox_crm.json (local copy), trace4.jsonl (hash chained), rollback bundle
```

## Planning versus execution

Planning (steps 1 to 6) reads data and writes files in a new run folder. It never changes the sandbox. Apply (step 8) is the only step that changes the sandbox, and only after `approval4.verify()`. Apply works from the approved plan and can only shrink it. If any apply-time read is not accepted, nothing is applied and the result is `HELD_UNVERIFIED`. Re-planning at apply time would let rows in that nobody approved; the `replan` lane measures that.

## Where AI is used, and where it is not

| step | how it decides | why |
|---|---|---|
| header mapping and value checks | slice 1 to 3 deterministic rules (vendored) | repeatable, auditable |
| Lead and Contact coverage | deterministic code (vendored `rig/coverage.py`) | opt-out state is a fact |
| numeric profile | deterministic regex | a number is a format, not a judgement |
| dependency diff | deterministic set comparison | ids either exist or do not |
| approval | a named human, in code | accountability |

Slice 4 adds no model path. Slice 3's optional Claude near-match proposer stays vendored and unused here. Nothing a model could say can loosen a hold, because no model output is read.

## Tighten-only rules

- The numeric profile can turn a mapped column into a held column. It never maps a column.
- Lead coverage can add held rows. It never releases a row slice 3 held.
- Apply can remove rows from the approved plan. It never adds one, and removals stay removed on resume and replay.
- A failed read holds rows or blocks the plan. It is never treated as clean.

## Permission boundaries

The fixture server answers GET only and returns 405 for POST, PUT, PATCH and DELETE. There is no CRM client, no send path and no Clay call. The only writes are files in the run folder, the state folder and the sandbox JSON copy.
