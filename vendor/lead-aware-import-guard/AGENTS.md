# AGENTS.md

Instructions for coding agents working in this repo.

1. Keep `vendor/` byte-identical to its SHA-256 pins.
2. Keep the hash-locked eval set unchanged; add a new version for new cases.
3. Keep the tighten-only rules: the numeric profile only holds columns, coverage only adds holds, apply only removes rows.
4. Keep approval bound to the SHA-256 of reviewed files, config and source; named humans only; 24 h TTL.
5. Keep all servers local and read-only. No real CRM writes, sends, Clay calls or deletes.
6. Before committing run `python run_demo.py`, `python run_evals.py`, `python -m evals4.failure_suite4` and `python -m unittest discover -s tests -t .`.
7. An agent can never approve a plan.
