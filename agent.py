"""Command line for post-import-reconciliation-ledger (F2 slice 5).

Reads local exports or a slice 4 release folder only. Performs NO CRM writes, NO deletes, NO sends.
There is no auto-approve flag. Every command is separate:
  python agent.py plan --case-dir sample_inputs --out outputs/run1
  python agent.py plan --slice4-dir sample_slice4_release --post-crm ... --job-results ... --history ... --manifest ... --out outputs/run2
  python agent.py show outputs/run1
  python agent.py decide outputs/run1 --item PROP-001 --decision approve --by rubia --note "reviewed"
  python agent.py approve outputs/run1 --approver rubia --sha256 <64-char sha256> --ack-items N
  python agent.py release outputs/run1
  python agent.py verify-trace outputs/run1
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from pir import ROOT
from pir.approval import ApprovalError
from pir.pipeline import record_decision, run_approve, run_plan, run_release, run_verify_trace
from pir.util import read_json, sha256_file

DEFAULT_POLICY = ROOT / "config" / "policy.json"
DEFAULT_APPROVERS = ROOT / "config" / "approvers.json"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Post-import reconciliation ledger (local files only).")
    sub = p.add_subparsers(dest="cmd", required=True)

    sp_plan = sub.add_parser("plan", help="Reconcile exports and write packet.json / packet.md / review_queue.csv.")
    sp_plan.add_argument("--case-dir", type=Path)
    sp_plan.add_argument("--slice4-dir", type=Path)
    sp_plan.add_argument("--post-crm", type=Path)
    sp_plan.add_argument("--job-results", type=Path)
    sp_plan.add_argument("--history", type=Path)
    sp_plan.add_argument("--manifest", type=Path)
    sp_plan.add_argument("--out", type=Path, required=True)
    sp_plan.add_argument("--policy", type=Path, default=DEFAULT_POLICY)

    sp_show = sub.add_parser("show", help="Display packet summary and SHA-256.")
    sp_show.add_argument("run_dir", type=Path)

    sp_dec = sub.add_parser("decide", help="Record a named-human decision for one review item.")
    sp_dec.add_argument("run_dir", type=Path)
    sp_dec.add_argument("--item", required=True)
    sp_dec.add_argument("--decision", choices=["approve", "reject"], required=True)
    sp_dec.add_argument("--by", required=True)
    sp_dec.add_argument("--note", default="")
    sp_dec.add_argument("--approvers", type=Path, default=DEFAULT_APPROVERS)

    sp_app = sub.add_parser("approve", help="Approve packet.json by full SHA-256 as a named human.")
    sp_app.add_argument("run_dir", type=Path)
    sp_app.add_argument("--approver", required=True)
    sp_app.add_argument("--sha256", required=True)
    sp_app.add_argument("--ack-items", type=int, required=True)
    sp_app.add_argument("--approvers", type=Path, default=DEFAULT_APPROVERS)
    sp_app.add_argument("--policy", type=Path, default=DEFAULT_POLICY)

    sp_rel = sub.add_parser("release", help="Write local release bundle (no CRM writes).")
    sp_rel.add_argument("run_dir", type=Path)

    sp_ver = sub.add_parser("verify-trace", help="Verify hash-chained audit.jsonl.")
    sp_ver.add_argument("run_dir", type=Path)

    args = p.parse_args(argv)
    try:
        if args.cmd == "plan":
            policy = read_json(args.policy)
            res = run_plan(
                out_dir=args.out,
                policy=policy,
                case_dir=args.case_dir,
                slice4_dir=args.slice4_dir,
                post_crm=args.post_crm,
                job_results=args.job_results,
                history=args.history,
                manifest=args.manifest,
            )
            pkt = res["packet"]
            print(f"planned: {pkt['import_id']}")
            print(f"packet_sha256: {res['packet_sha256']}")
            print(f"incidents: {len(pkt['incidents'])} | proposals: {len(pkt['proposals'])} | blockers: {len(pkt['blockers'])}")
            for inc in pkt["incidents"]:
                print(f"| {inc['incident_id']} | {inc['code']} | {inc['record_id']} | {inc['field']} |")
            return 0

        if args.cmd == "show":
            pkt_path = args.run_dir / "packet.json"
            pkt = read_json(pkt_path)
            print(f"import_id: {pkt['import_id']}")
            print(f"packet_sha256: {sha256_file(pkt_path)}")
            print((args.run_dir / "packet.md").read_text(encoding="utf-8"))
            return 0

        if args.cmd == "decide":
            entry = record_decision(
                args.run_dir,
                item_id=args.item,
                decision=args.decision,
                decided_by=args.by,
                approvers_path=args.approvers,
                note=args.note,
            )
            print(f"decided: {entry['item_id']} -> {entry['decision']} by {entry['decided_by']}")
            return 0

        if args.cmd == "approve":
            policy = read_json(args.policy)
            rec = run_approve(
                args.run_dir,
                approver_id=args.approver,
                packet_sha256=args.sha256,
                ack_items=args.ack_items,
                approvers_path=args.approvers,
                policy=policy,
            )
            print(f"approved: {rec['import_id']} by {rec['approver_id']} (expires {rec['expires_at']})")
            return 0

        if args.cmd == "release":
            res = run_release(args.run_dir)
            print(f"released: {res['json']} (approved proposals: {res['approved_count']}, rejected: {res['rejected_count']})")
            return 0

        if args.cmd == "verify-trace":
            ok, n, msg = run_verify_trace(args.run_dir)
            print(f"trace: {'OK' if ok else 'FAIL'} ({n} entries) - {msg}")
            return 0 if ok else 1

    except (ApprovalError, ValueError, FileNotFoundError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
