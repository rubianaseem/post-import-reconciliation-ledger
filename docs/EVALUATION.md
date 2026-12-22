# Evaluation

All cases are synthetic and author-labelled (`evals/build_cases_v1.py`). Results measure consistency with my written policy, not real-world business lift or production scale.

## Locking discipline

1. **Commit 1** (`5ab3c9d`) committed `evals/cases_v1/{dev,heldout,adversarial}` and locked all 168 held-out files in `evals/cases_v1_heldout.sha256` before any `pir/` code existed.
2. `run_evals.py` verifies every SHA-256 line in `evals/cases_v1_heldout.sha256` before scoring.

## Run history (honest disclosure)

- **Run 1** (first execution of `run_evals.py`): exact incident/proposal match was 20/20 dev, 24/24 held-out, 10/10 adversarial, but blockers were **19/20 dev** and **23/24 held-out**. Bug found: when a job row carried a mismatched `plan_sha256` while the plan file itself matched, `reconcile.py` emitted the `PLAN_HASH_MISMATCH` incident but did not append it to `blockers`.
- **Run 2** (after adding the 1-line blocker append in `pir/reconcile.py`): 20/20 dev, 24/24 held-out, 10/10 adversarial for both incidents/proposals and blockers.
- **Failure suite run 1**: 35/36 passed; `slice4_clean_reads_real_demo` failed because `trace4.jsonl` uses slice 1's `sha256(prev_hash + canonical_json(body))` formula rather than plain `sha256(body)`. Updated `_verify_hash_chain_generic` in `pir/ingest.py`; re-ran to 36/36.

## Measured results (Run 2, `python run_evals.py`)

| Split | Cases | Exact match | Blockers exact | Silent missed (vs count check) | Integrity missed (vs count / naive) | OOB clobbered (vs naive) | Stale/bad accepted (vs baselines) | Replay false dupes (vs naive) | Review items |
|---|---|---|---|---|---|---|---|---|---|
| dev | 20 | 20/20 | 20/20 | 0/7 (7/7) | 0/5 (3/5 / 5/5) | 0 (2) | 0/2 (2/2) | 0 (1) | 19 |
| heldout | 24 | 24/24 | 24/24 | 0/8 (8/8) | 0/6 (4/6 / 6/6) | 0 (2) | 0/4 (4/4) | 0 (1) | 20 |
| adversarial | 10 | 10/10 | 10/10 | 0/2 (2/2) | 0/2 (2/2 / 2/2) | 0 (1) | 0/3 (3/3) | 0 (0) | 8 |

## Limits

- Both dev and held-out cases were written by me; sealing proves ordering, not independent authorship.
- Held-out varies domains, record IDs, formatting (BOM, mixed timestamps, uppercase/NBSP emails) and compounds, but shares the same failure taxonomy as dev.
- Real CRM exports can introduce encoding quirks, custom object schemas, multi-email association merges and partial webhook delivery not represented here.
