# CLAUDE.md

Lead-aware CRM import guard (F2 slice 4). Python standard library only.

- Run: `python run_demo.py`, `python run_evals.py`, `python -m evals4.failure_suite4`, `python -m unittest discover -s tests -t .`
- Never edit `vendor/`; it is slice 3 pinned by `vendor/VENDOR.sha256`.
- Never edit `evals4/cases_v4/` or its lock. New cases go in a new version.
- Apply may only remove rows from the approved plan, never add. Failed reads fail closed.
- No auto-approve path. Agents cannot approve. No CRM writes, sends, Clay calls or deletes.
- No emojis in docs.
