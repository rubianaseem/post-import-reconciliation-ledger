# Details

## How this runs today (and what production would add)

| part | status |
|---|---|
| slice 3 plan, memory, sandbox apply, rollback (vendored) | implemented upstream, reused unchanged |
| Salesforce Lead read, Lead + Contact coverage | implemented, tested locally on synthetic data |
| remove-only apply re-read | implemented, tested locally |
| stricter numeric profile | implemented, tested locally |
| dependency connector | implemented against a mock; workflow and list shapes follow HubSpot docs, report and list inventories are mocks |
| live HubSpot or Salesforce | not integrated (no auth, fixture shapes only) |
| model path | none in slice 4 |
| production | no |

Production would add OAuth clients with read-only scopes, real pagination limits, a scheduler for apply-time re-reads, a reviewed process for dependency inventories, and a real labelled import sample.

## API cost assumptions

The core uses only the Python standard library and calls only the local fixture server, so it has no API cost. No model is called, so there is no token cost. No account or financial access is used or needed.

## Stack-swap table

| part | here | could be swapped for |
|---|---|---|
| HubSpot reads | local fixture | HubSpot CRM APIs with a private app token, read-only scopes |
| Salesforce reads | local fixture | Salesforce REST query API, read-only integration user |
| dependency reads | mock workflows, lists, report inventory | Workflows v4 and Lists v3 APIs; a report export for reports |
| sandbox | JSON file | a HubSpot sandbox portal, only after a separate review |
| approval record | JSON file | a signed record in a ticketing system |

## Customise for your stack

- `config/policy4.json`: numeric fit threshold, number properties, approval TTL.
- `config/approvers.json`: named humans and their maximum tier.
- `sample_salesforce_records.csv`, `sample_inclusion_list.csv`, `sample_dependencies.json`: replace with your own exports when adapting; keep real personal data out of the repo.
