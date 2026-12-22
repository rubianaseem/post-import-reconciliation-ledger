# Failure modes

Checked by `python -m evals4.failure_suite4`.

| failure | behaviour |
|---|---|
| 429 with Retry-After | wait the header value, retry within the attempt budget |
| Retry-After above the cap | FETCH_FAILED, read refused |
| 5xx or malformed JSON | exponential backoff, then FETCH_FAILED |
| 403 | not retried, FETCH_FAILED |
| crash between pages | checkpoint kept; next call resumes (OK_RESUMED) |
| drift between pages | SNAPSHOT_DRIFT after max passes |
| Lead or Contact read fails at plan | coverage unverified, every row held |
| dependency read fails or is stale at plan | plan blocked, approval refused |
| Lead, Contact, membership or dependency read fails at apply | HELD_UNVERIFIED, nothing applied |
| live schema changed since review | apply refused |
| no approval, agent identity, short hash, wrong item count, expired TTL | refused |
| reviewed file, config, slice 4 source or vendored coverage source edited after approval | approval void |
| crash mid-apply | resume finishes; rows removed earlier stay removed |
| replay | idempotent; a removed row is not added back even if it becomes safe |
| opt-out after approval | row removed at apply |
| row held at plan becomes safe | never added |
