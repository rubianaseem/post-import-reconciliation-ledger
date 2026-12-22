# Review packet imp4-37c59cfd9d (slice 4)

SYNTHETIC DEMO DATA. No CRM writes by this tool.

Risk tier: **high** (slice 3 tier high). Review items: 5. Rows in the plan: [2, 3, 5, 7].

## Slice 4 reads (Salesforce Lead, Salesforce Contact, inclusion memberships, HubSpot contacts, dependencies)

| source | verdict | records | requests | detail |
|---|---|---|---|---|
| dependencies | OK | 12 | 12 | 12 dependencies |
| hs_contacts | OK | 24 | 8 | 24 records in 8 page(s) |
| hs_memberships | OK | 3 | 1 | 3 records in 1 page(s) |
| sf_contact | OK | 4 | 2 | 4 records in 2 page(s) |
| sf_lead | OK | 4 | 2 | 4 Leads |

## Slice 4 findings

- COVERAGE_OPTOUT_NOT_SYNCED (high) row 1: Salesforce Lead is opted out; this contact is not syncing with HubSpot, so the opt-out will not arrive until first sync; row held
- COVERAGE_OPTOUT_NOT_SYNCED (high) row 4: Salesforce Lead is opted out; this contact is not syncing with HubSpot, so the opt-out will not arrive until first sync; row held
- DEPENDENCY_NEW_SINCE_LOCAL_FILE (medium): list ls-303 'Headcount over 200' exists at the source but not in the reviewed local file; references numemployees
- DEPENDENCY_NEW_SINCE_LOCAL_FILE (medium): workflow wf-106 'Revenue tier routing' exists at the source but not in the reviewed local file; references annual_revenue

Slice 3's packet is in slice3/<run>/review_packet3.md and is part of this bundle.

Apply re-reads coverage and dependencies and can only remove rows from this plan, never add.

Approve with: python agent.py approve <run_dir> --approver <your-id> --sha256 <review_bundle4.json sha256> --ack-items N
