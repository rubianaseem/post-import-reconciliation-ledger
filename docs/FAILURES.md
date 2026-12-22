# Failure Modes and Security Suite

Reproducible with `python -m evals.failure_suite` (36/36 passing).

## What the suite tests

- **Approval and identity controls**: refuses `claude-agent`, `gpt-5`, `grok-bot`, `automation-svc`, `system`, unknown users, agent decisions, low-tier approvers on high/critical incidents, short hashes, wrong hashes, wrong `--ack-items`, undecided review items, expired approvals, and release without approval.
- **Tampering and audit integrity**: voids approval if `packet.json` or `decisions.json` changes after approval; blocks approval if an input file changes after `plan`; detects tampered `audit.jsonl`; detects tampered `sample_slice4_release/diff4.json`; verifies all 184 pinned vendor files.
- **Untrusted inputs**: ignores prompt injections inside `error_message` and `crm_note`; escapes leading `=`, `+`, `-`, `@` in CSV exports (`'=CMD...`); blocks path traversal; quarantines malformed job rows as dead letters.
- **Operational correctness**: blocks stale, missing and future export timestamps; blocks mismatched plan hashes; never collapses blank `idempotency_key` creates as replays; preserves deterministic byte-identical replay; protects out-of-band human edits; keeps opt-out restoration critical alongside unrelated out-of-band edits; enforces the 14-day HubSpot restore cutoff; reads and verifies the real slice 4 demo folder including removed-row detection.
- **No silent external action**: confirms no `--auto-approve` or `--yes` flag exists in `agent.py`, and `release` writes `local_only: true, crm_writes_performed: false`.
