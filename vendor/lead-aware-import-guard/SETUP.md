# Setup

## 1. Environment

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

Python 3.10 or later. Only the standard library is used.

## 2. Sample run

```bash
python run_demo.py
python agent.py plan sample_import_event_export.csv
python agent.py show <run_dir>
python agent.py approve <run_dir> --approver rubia --sha256 <review_bundle4.json sha256> --ack-items <N>
python agent.py apply <run_dir>
python agent.py rollback <run_dir>
python agent.py verify-trace <run_dir>
```

## 3. Evals and tests

```bash
python run_evals.py --write
python -m evals4.failure_suite4
python -m unittest discover -s tests -t .
python -m evals4.build_cases_v4 --check
```

## 4. API key

None. Slice 4 makes no model calls.

## 5. Real data sources

This repo talks only to its local fixture server. To adapt it, write read-only clients for HubSpot (properties, list memberships, contacts, workflows, lists) and Salesforce (Contact and Lead queries) that return the same verdicts, and keep GET-only access with read-only scopes. Do not commit tokens or personal data.

## 6. Extending with Cursor, Claude Code, Codex CLI or Grok

Open the repo and point the tool at `AGENTS.md` or `CLAUDE.md`. Rules: never edit `vendor/`, never add an auto-approve path, never let apply add rows, never change the locked held-out cases, and run the commands in section 3 before committing.

## 7. Troubleshooting

| symptom | cause and fix |
|---|---|
| `cases_v4 lock: BROKEN` | a locked case file or the builder changed. Restore it with git. |
| `approval is void` | a reviewed file, config or source changed after approval. Re-plan and approve again. |
| `HELD_UNVERIFIED` | an apply-time read failed or was stale. Check `apply_evidence.json`. Nothing was applied. |
| `blocked plans cannot be approved` | the dependency read failed or slice 3 blocked the plan. Fix the cause and re-plan. |
| vendored test fails | something under `vendor/` changed. Restore it with `git checkout vendor/`. |
