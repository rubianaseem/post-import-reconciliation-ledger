"""Command line for slice 4. Every command reads through a LOCAL fixture server (synthetic data); nothing calls a real CRM.

  python agent.py plan sample_import_event_export.csv
  python agent.py show <run_dir>
  python agent.py approve <run_dir> --approver rubia --sha256 <review_bundle4.json sha256> --ack-items N
  python agent.py apply <run_dir>
  python agent.py rollback <run_dir>
  python agent.py verify-trace <run_dir>
Options: --state DIR (default .state), --out DIR (default outputs/runs),
         --salesforce FILE (default sample_salesforce_records.csv), --dependencies FILE (default sample_dependencies.json).
There is no auto-approve flag. Apply re-reads coverage and dependencies and can only remove rows from the approved plan.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

import lig
from ccp.approval import ApprovalError
from ccp.audit import verify
from ccp.util import read_json, sha256_file
from rig import pipeline3 as P3

from lig import ROOT, approval4, fixtures4 as F4, pipeline4 as P4, world as W

STATE_WORLD = "world4.json"


def save_world(state: Path, sf_path: Path, deps_path: Path):
    state.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(sf_path, state / "salesforce_records.csv")
    shutil.copyfile(deps_path, state / "dependencies.json")


def load_world(state: Path, now: datetime) -> F4.World:
    box = state / "sandbox_crm.json"
    if not box.exists():
        state.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(W.SANDBOX_SEED, box)
    if not (state / "salesforce_records.csv").exists():
        save_world(state, ROOT / "sample_salesforce_records.csv", ROOT / "sample_dependencies.json")
    sb = read_json(box)
    sf = [{"object": r["object"], "Email": r["Email"], "HasOptedOutOfEmail": r["HasOptedOutOfEmail"].lower() == "true",
           "IsConverted": r.get("IsConverted", "false").lower() == "true"} for r in W.rows_from(state / "salesforce_records.csv")]
    return W.build(now, sb, sf, W.sample_inclusion(), read_json(state / "dependencies.json")["dependencies"])


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["plan", "show", "approve", "apply", "rollback", "verify-trace"])
    ap.add_argument("target")
    ap.add_argument("--state", default=str(ROOT / ".state"))
    ap.add_argument("--out", default=str(ROOT / "outputs" / "runs"))
    ap.add_argument("--approver")
    ap.add_argument("--sha256")
    ap.add_argument("--ack-items", type=int)
    ap.add_argument("--salesforce", default=str(ROOT / "sample_salesforce_records.csv"))
    ap.add_argument("--dependencies", default=str(ROOT / "sample_dependencies.json"))
    a = ap.parse_args(argv)
    now = datetime.now(timezone.utc).replace(microsecond=0)
    state = Path(a.state)
    cfg4 = P4.load_cfg4(state_dir=state)
    box = state / "sandbox_crm.json"
    try:
        if a.command == "plan":
            save_world(state, Path(a.salesforce), Path(a.dependencies))
            w = load_world(state, now)
            with F4.FixtureServer(w) as srv:
                r = P4.plan(a.target, base=srv.url, sandbox_path=box, out_dir=a.out, now=now, cfg4=cfg4)
            ev = read_json(Path(r["run_dir"]) / "connector_evidence4.json")
            print(f"run {r['run_id']}: tier {r['tier']}, review items {r['review_items']}, rows in plan {r['approved_rows']}")
            print("reads: " + ", ".join(f"{k} {v['verdict']}" for k, v in ev.items()))
            print(f"run dir: {r['run_dir']}")
            print(f"review bundle sha256: {r['bundle4_sha256']}")
            print("[offline: deterministic checks only, no model used]")
        elif a.command == "show":
            m = read_json(Path(a.target) / "manifest4.json")
            print(f"run {m['run_id']}: tier {m['tier']}, review items {m['review_items']}, rows in plan {m['approved_rows']}")
            print(f"read review_packet4.md and review_queue4.csv, then approve with --sha256 {sha256_file(Path(a.target) / approval4.BUNDLE4)} "
                  f"--ack-items {m['review_items']}")
        elif a.command == "approve":
            r = approval4.approve(a.target, a.sha256 or "", a.approver or "", now, cfg4, a.ack_items if a.ack_items is not None else -1)
            print(f"approved by {r['name']} until {r['expires_at']}")
        elif a.command == "apply":
            w = load_world(state, now)
            with F4.FixtureServer(w) as srv:
                res = P4.apply(a.target, base=srv.url, sandbox_path=box, now=now, cfg4=cfg4)
            print(f"apply {res['status']}: applied {res['applied']} ops, rows {res.get('applied_rows')}, "
                  f"removed at apply {res.get('removed_at_apply')}" + (f", reason {res['reason']}" if res.get("reason") else ""))
        elif a.command == "rollback":
            print(f"rollback: {json.dumps(P4.rollback(a.target, sandbox_path=box, now=now))}")
        elif a.command == "verify-trace":
            ok, msg = verify(Path(a.target) / "trace4.jsonl")
            print(f"trace4.jsonl: {msg}")
            return 0 if ok else 1
    except (ApprovalError, P3.sandbox.SandboxError if hasattr(P3, "sandbox") else ApprovalError) as exc:
        print(f"refused: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
