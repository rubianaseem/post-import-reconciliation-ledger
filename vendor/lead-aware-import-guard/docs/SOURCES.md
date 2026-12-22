# Sources

Nothing below was copied. Code and text are my own, or my own earlier repos vendored unchanged.

## Documentation

- HubSpot Knowledge Base, "Sync Salesforce leads and contacts to HubSpot" (last updated 31 Aug 2026): https://knowledge.hubspot.com/integrations/sync-salesforce-leads-and-contacts-to-hubspot. Basis of the coverage check (simplified). It says opt-out sync applies when "the Email Opt Out checkbox is selected on their Salesforce lead or contact record".
- Salesforce, Lead field reference: https://developer.salesforce.com/docs/atlas.en-us.sfFieldRef.meta/sfFieldRef/salesforce_field_reference_Lead.htm. Lead has its own Email Opt Out (HasOptedOutOfEmail).
- HubSpot Knowledge Base, "Review and troubleshoot record import errors" (last updated 1 Dec 2026): https://knowledge.hubspot.com/import-and-export/troubleshoot-import-errors. "Could not parse number": a number property value with non-numeric characters is not imported, while the record is.
- HubSpot Workflows v4 API, retrieve workflows: https://developers.hubspot.com/docs/api-reference/legacy/automation/workflows/get-workflows. The list returns summary fields; details need `GET /automation/v4/flows/{flowId}`.
- HubSpot Lists API guide: https://developers.hubspot.com/docs/api-reference/legacy/crm/lists/guide. `includeFilters=true` returns list filter definitions. Listing lists by search is a POST, so the list inventory here is a mock GET.
- X, 27 Nov 2026, @_biggids: https://x.com/_biggids/status/2126337466290373026 lists "rate limits, retries, error alerts" and stopping a sync that pushes "the same lead 5 times". Motivation for idempotent apply and replay.

## My earlier repos (vendored or linked)

- Slice 3: https://github.com/rubianaseem/recurring-crm-import-guard (vendored unchanged at 8431fba, SHA-256 pinned)
- Slice 2: https://github.com/rubianaseem/crm-import-failclosed-gate
- Slice 1: https://github.com/rubianaseem/crm-change-control-plane
- F4 slice 4: https://github.com/rubianaseem/consent-coverage-send-gate (found the Contact-only gap; not vendored here, its approach of separate Lead and Contact reads is followed)

LinkedIn was not covered for this slice.
