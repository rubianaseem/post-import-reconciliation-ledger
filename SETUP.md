# Setup

## 1. Create a fresh virtual environment

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

No external packages are required. The core uses Python 3.10+ standard library only.

## 2. Run the sample demo and verification suites

```bash
python run_demo.py
python run_evals.py
python -m evals.failure_suite
python -m unittest discover -s tests -t .
```

## 3. Run the CLI manually

```bash
python agent.py plan --case-dir sample_inputs --out outputs/manual
python agent.py show outputs/manual
python agent.py decide outputs/manual --item PROP-001 --decision approve --by rubia --note "confirmed opt-out restore"
python agent.py approve outputs/manual --approver rubia --sha256 <64-char packet sha256> --ack-items <N>
python agent.py release outputs/manual
python agent.py verify-trace outputs/manual
```

To reconcile a slice 4 (`lead-aware-import-guard`) release folder:

```bash
python agent.py plan --slice4-dir sample_slice4_release \
  --post-crm post.csv --job-results job.csv --history history.csv --manifest manifest.json \
  --out outputs/s4_check
```

## 4. Optional API key

None is needed today. `.env.example` lists `ANTHROPIC_API_KEY=` only as a placeholder for optional future explanation summaries; no code reads or calls it in slice 5.

## 5. Connecting real data sources (read-only exports)

- **HubSpot**: export the post-import contact/company list, download any import error summary CSV, and export property history for modified records. Save timestamps in `export_manifest.json`.
- **Salesforce Bulk API 2.0**: download `/services/data/vXX.X/jobs/ingest/<jobID>/successfulResults/` and `failedResults/` CSVs, plus unprocessed rows, and map `sf__Id`, `sf__Created`, and `sf__Error` into `import_job_results.csv`.
- Strip or mask real PII before saving anything locally, and never commit live exports to Git.

## 6. Extending with Cursor, Claude Code, Codex CLI or Grok

- Keep all hard checks (hash binding, freshness, opt-out stickiness, out-of-band edit holds, 14-day cutoff) deterministic.
- Use AI tools only to draft tests, summarize `packet.md` for non-technical reviewers, or build read-only export adapters.
- Follow `CLAUDE.md` and `AGENTS.md`: never add auto-approve flags or CRM write paths.

## 7. Troubleshooting

- `LOCK CHECK FAILED`: a file in `evals/cases_v1/heldout` was modified after commit 1. Restore it from git.
- `approval refused due to blockers`: inspect `packet.md` for `STALE_EXPORT`, `MISSING_EXPORT_TIME`, `FUTURE_EXPORT_TIME`, `PLAN_HASH_MISMATCH`, or `UNAPPROVED_IMPORT_RUN`.
- `approval void`: `packet.json` or `decisions.json` changed after approval; re-plan and obtain a fresh approval.
