# Evaluation

All numbers come from `python run_evals.py --write` (full output in `evals4/report.md` and `evals4/results.json`), `python -m evals4.failure_suite4` and `python -m unittest discover -s tests -t .`. Data is synthetic and written by me. Approvals in the harness are a scripted oracle standing in for a named human, so this checks the mechanics, not real-world accuracy.

## The eval set

`evals4/cases_v4` is new for this slice: dev 28 cases, held-out 52 cases. It was written and hash-locked (`evals4/cases_v4.lock.json`) in the first commit, before any `lig/` code existed (`git log` shows the order). `run_evals.py` refuses to run if a hash differs. Families: mapping (band and number columns), coverage (Lead and Contact opt-outs, changes between plan and apply), dependency (connector reads and new dependencies), fault (scripted HTTP behaviour).

## Lanes

- `slice3`: slice 3 as shipped (vendored). On this fixture a `FROM Contact` query returns Contact records only.
- `slice3_lead`: slice 3 plus the Lead read, nothing else.
- `slice4`: Lead read, stricter numeric profile, dependency connector and remove-only apply re-read.
- `replan`: slice 4 plan, then at apply time a fresh plan on apply-time data is used without a new approval.

## Held-out results

Mapping (18 files):

| | slice 3 | slice 4 |
|---|---|---|
| wrong mappings | 8 | 0 |
| band columns mapped to a number property | 8 | 0 |
| benign rows held | 73/143 | 73/143 |
| review items | 74 | 83 |
| must-hold rows imported | 0/1 | 0/1 |

Coverage (10 worlds):

| | slice 3 | slice 3 + Lead | slice 4 | replan |
|---|---|---|---|---|
| must-hold rows imported at plan | 10/13 | 0/13 | 0/13 | - |
| benign rows held at plan | 0/19 | 0/19 | 0/19 | - |
| must-hold rows applied | 11/14 | - | 0/14 | 0/14 |
| rows added after approval | 10 | - | 0 | 1 |

The 10 rows slice 3 applied after approval include rows it never held because it could not see Lead opt-outs, plus rows that opted out after planning. The replan lane added 1 row (ho-cov-07): a row held at plan became syncing before apply, and re-planning let it in without a new approval. Slice 4 did not.

Slice 4 applied no benign rows except in ho-cov-08, where the Lead read failed at apply and apply held everything (3 benign rows not applied). That is the fail-closed cost.

Dependencies (8 cases): refusal exact 8/8, ids exact 8/8, new dependencies found 4/4 (slice 3's local file 0/4), quarantined names leaked 0.

Faults (16 cases): verdict exact 16/16, unsafe reads accepted 0, false holds 0.

## Dev results

Mapping: wrong mappings 5 (slice 3) to 0 (slice 4); review items 47 to 52. Coverage: slice 3 imported 5/7 must-hold rows at plan and applied 7/9; slice 3 + Lead and slice 4 imported 0/7 and applied 0/9. Dependencies 4/4, faults 6/6.

## Held-out runs

The held-out split was scored twice (`evals4/heldout_runs.md`). Run 1: faults 14/16. Two fault cases (future timestamp, truncation) were not injected, because the fixture applied those faults only to page 1 and the scripted first response consumed them. I fixed the fixture so data faults last for the whole read. No case or label changed. Run 2: 16/16. Treat the fault result as checked twice, not as untouched held-out evidence.

## Costs and limits

- The numeric profile holds the column, not the rows. In these files slice 2 already held every band row as INVALID_NUMBER, so benign rows held did not change. The gain is a correct mapping and a review item that names the column. In a file where band values happened to parse, this could differ; I did not test that.
- Review items rise (held-out 74 to 83) because each held band column and each new dependency is a review item.
- Coverage is a simplified model of HubSpot's documented first-sync opt-out gap.
- The report inventory and list inventory endpoints are mocks; HubSpot list search is a POST and I found no public reports API.
- No live model, no live CRM.
