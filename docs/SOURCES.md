# Sources and Inspiration

Checked on 22 December 2026 (Europe/London). No external code or prose was copied; short quotes are credited inline.

## Primary technical documentation

- HubSpot Knowledge Base, "Review and troubleshoot record import errors" (last updated 22 December 2026): https://knowledge.hubspot.com/import-and-export/troubleshoot-import-errors — documents >1,000-row unresolved error caveat and why created/updated counts can differ from input rows (secondary email merging).
- HubSpot Knowledge Base, "Restore CRM changes" (last updated 16 November 2026): https://knowledge.hubspot.com/object-settings/restore-crm-changes — documents Super Admin requirement, 14-day restore window, single change type per restore, typed change-count confirmation, and CSV restore summary export.
- Salesforce Developers, Bulk API 2.0 "Get Job Successful Record Results": https://developer.salesforce.com/docs/atlas.en-us.api_asynch.meta/api_asynch/get_job_successful_results.htm — `sf__Created` and `sf__Id` CSV output contract.
- Salesforce Developers, Bulk API 2.0 "Get Job Failed Record Results": https://developer.salesforce.com/docs/atlas.en-us.api_asynch.meta/api_asynch/get_job_failed_results.htm — `sf__Error` and `sf__Id` CSV output contract.

## Recent public operator posts (X public search)

- @backa_ai (19 Dec 2026): https://x.com/backa_ai/status/2134378985865826481 — HubSpot import overwrote wrong column on 2,318 contacts; notes restoring old values from property history. (Note: HubSpot KB updated 16 Nov 2026 shows a native 14-day Restore CRM changes tool exists for Super Admins.)
- @HeadachelessAI (16 Dec 2026): https://x.com/HeadachelessAI/status/2133209921181069729 — "Successful imports != reliable data" (duplicates, broken relationships, silent inconsistencies).
- @ExactWorkCA (22 Dec 2026): https://x.com/ExactWorkCA/status/2135391569897209929 — secondary-email matching risk (duplicate vs overwrite vs review).
- @CloudFoxHQ (30 Oct 2026): https://x.com/CloudFoxHQ/status/2116153139770388900 — notes HubSpot property-history restore is Super Admins only with affected-record preview.

## Other checks

- GitHub search (`gh search repos` for HubSpot import / Salesforce rollback): returned general import scripts (`HubSpot/sample-apps-imports`, etc.); no post-import reconciliation and hash-bound rollback ledger reused.
- LinkedIn: not covered (no sanctioned connector path in this run).
- Original inspiration (reference only, linked comment repo not inspected): https://lnkd.in/p/eJhCh6P5
- Vendored upstream (MIT, own repo, 184 files SHA-256 pinned in `vendor/VENDOR.sha256`): https://github.com/rubianaseem/lead-aware-import-guard at commit `9a704758800ce6540226d27afaff5223f4be2f9c`.
