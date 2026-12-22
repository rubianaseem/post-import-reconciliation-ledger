# Vendored slice (unchanged, SHA-256 pinned)

`recurring-crm-import-guard/` is an exact copy (`git archive`) of my own published repo
[recurring-crm-import-guard](https://github.com/rubianaseem/recurring-crm-import-guard) (F2 slice 3) at commit
`8431fba58140a287df11aa098a3ff4376972416e`. MIT, same author. It vendors slice 2
([crm-import-failclosed-gate](https://github.com/rubianaseem/crm-import-failclosed-gate)), which vendors slice 1
([crm-change-control-plane](https://github.com/rubianaseem/crm-change-control-plane)).

Slice 4 reuses slice 3's plan, memory, approval and sandbox apply, `rig/coverage.py` (the sync-coverage check) and
`rig/connectors.py` (the GET-only HTTP client with retries). `VENDOR.sha256` pins every file; `tests/test_vendored.py`
fails if any vendored file differs or goes missing. Fixes belong upstream; slice 4 only adds code around this folder (`lig/`).
