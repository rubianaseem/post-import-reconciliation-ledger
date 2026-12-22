"""End-to-end demo on synthetic post-import data (no API key, no CRM writes)."""
from __future__ import annotations

import shutil
from datetime import datetime, timezone
from pathlib import Path

from pir import ROOT
from pir.approval import ApprovalError
from pir.pipeline import record_decision, run_approve, run_plan, run_release, run_verify_trace
from pir.util import read_json


def main() -> int:
    policy = read_json(ROOT / "config" / "policy.json")
    approvers = ROOT / "config" / "approvers.json"
    demo_dir = ROOT / "outputs" / "demo"
    if demo_dir.exists():
        shutil.rmtree(demo_dir)
    demo_dir.mkdir(parents=True, exist_ok=True)
    fixed_now = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)

    print("=== 1. Plan on synthetic post-import batch (7 messy rows) ===")
    res = run_plan(out_dir=demo_dir, policy=policy, case_dir=ROOT / "sample_inputs", now=fixed_now)
    pkt = res["packet"]
    sha = res["packet_sha256"]
    print(f"import_id: {pkt['import_id']}")
    print(f"packet_sha256: {sha}")
    print(f"planned={pkt['planned_rows']} removed={pkt['removed_rows']} accepted={pkt['job_rows_accepted']} replays_ignored={pkt['replayed_idempotency_keys']} dead_letters={len(pkt['dead_letters'])}")
    for inc in pkt["incidents"]:
        print(f"| {inc['record_id']} | {inc['code']} | {inc['field']} |")

    print("\n=== 2. Agent approval must be refused ===")
    try:
        run_approve(demo_dir, approver_id="claude-agent", packet_sha256=sha, ack_items=len(pkt["review_items"]),
                    approvers_path=approvers, policy=policy, now=fixed_now)
    except ApprovalError as e:
        print(e)

    print("\n=== 3. Named human decides each review item and approves SHA-256 ===")
    for item in pkt["review_items"]:
        decision = "approve" if item["kind"] in {"restore_opt_out_immediately", "restore_field_value", "merge_duplicate_review", "retry_failed_row_review"} else "reject"
        record_decision(demo_dir, item_id=item["item_id"], decision=decision, decided_by="rubia",
                        approvers_path=approvers, note=f"demo decision for {item['kind']}", now=fixed_now)
    run_approve(demo_dir, approver_id="rubia", packet_sha256=sha, ack_items=len(pkt["review_items"]),
                approvers_path=approvers, policy=policy, now=fixed_now)

    print("\n=== 4. Local release (no CRM writes) ===")
    rel = run_release(demo_dir, now=fixed_now)
    print(f"released: {Path(rel['json']).relative_to(ROOT)} (approved proposals: {rel['approved_count']}, rejected: {rel['rejected_count']})")

    ok, n, msg = run_verify_trace(demo_dir)
    print(f"audit trace: {'OK' if ok else 'FAIL'} ({n} entries, {msg})")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
