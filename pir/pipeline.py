"""CLI orchestration for plan -> show -> decide -> approve -> release -> verify-trace."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from .approval import ApprovalError, approve_packet, is_refused_identity, load_approvers, verify_approval
from .audit import append_event, verify_chain
from .ingest import load_slice4_release, load_standalone
from .reconcile import reconcile
from .release import write_local_release
from .util import iso_utc, read_json, sha256_file, write_csv_safe, write_json


def _render_packet_md(packet: dict[str, Any]) -> str:
    lines = [
        f"# Reconciliation Packet: {packet['import_id']}",
        "",
        f"- Source mode: `{packet['source_mode']}`",
        f"- Plan SHA-256: `{packet['plan_sha256']}`",
        f"- Reconciled at: `{packet['reconciled_at']}`",
        f"- Planned rows: {packet['planned_rows']} | Removed rows: {packet['removed_rows']} | Job rows accepted: {packet['job_rows_accepted']} | Replays ignored: {packet['replayed_idempotency_keys']} | Dead letters: {len(packet['dead_letters'])}",
        "",
    ]
    if packet.get("blockers"):
        lines += ["## Blockers (approval refused until resolved)", ""]
        for b in packet["blockers"]:
            lines.append(f"- `{b['code']}`: {b['detail']}")
        lines.append("")
    lines += ["## Incidents", ""]
    if packet["incidents"]:
        lines.append("| ID | Code | Severity | Record | Field | Detail |")
        lines.append("|---|---|---|---|---|---|")
        for inc in packet["incidents"]:
            lines.append(f"| {inc['incident_id']} | {inc['code']} | {inc['severity']} | {inc['record_id']} | {inc['field']} | {inc['detail']} |")
    else:
        lines.append("No incidents detected.")
    lines += ["", "## Review queue (proposals)", ""]
    if packet["proposals"]:
        lines.append("| Proposal | Action | Priority | Record | Field | Current | Proposed |")
        lines.append("|---|---|---|---|---|---|---|")
        for p in packet["proposals"]:
            lines.append(f"| {p['proposal_id']} | {p['action']} | {p['priority']} | {p['record_id']} | {p['field']} | `{p['current_value']}` | `{p['proposed_value']}` |")
    else:
        lines.append("No remediation proposals.")
    return "\n".join(lines) + "\n"


def run_plan(
    *,
    out_dir: Path,
    policy: dict[str, Any],
    case_dir: Path | None = None,
    slice4_dir: Path | None = None,
    post_crm: Path | None = None,
    job_results: Path | None = None,
    history: Path | None = None,
    manifest: Path | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    if case_dir is not None:
        bundle = load_standalone(case_dir, policy)
        from . import ROOT as _REPO_ROOT
        try:
            src_dir = case_dir.resolve().relative_to(_REPO_ROOT.resolve()).as_posix()
        except ValueError:
            src_dir = str(case_dir.resolve())
    elif slice4_dir is not None and post_crm and job_results and history and manifest:
        bundle = load_slice4_release(slice4_dir, post_crm, job_results, history, manifest, policy)
        src_dir = str(slice4_dir.resolve())
    else:
        raise ValueError("Provide either --case-dir OR (--slice4-dir, --post-crm, --job-results, --history, --manifest)")

    packet = reconcile(bundle, policy)
    packet["source_dir"] = src_dir if case_dir is not None else ""
    write_json(out_dir / "packet.json", packet)
    (out_dir / "packet.md").write_text(_render_packet_md(packet), encoding="utf-8")
    write_csv_safe(
        out_dir / "review_queue.csv",
        ["item_id", "kind", "priority", "record_id", "email", "field", "summary", "status"],
        packet["review_items"],
    )
    write_json(out_dir / "decisions.json", {})
    pkt_sha = sha256_file(out_dir / "packet.json")
    append_event(out_dir / "audit.jsonl", "plan", {
        "import_id": packet["import_id"],
        "packet_sha256": pkt_sha,
        "incidents": len(packet["incidents"]),
        "proposals": len(packet["proposals"]),
        "blockers": len(packet["blockers"]),
    }, ts=now)
    return {"packet": packet, "packet_sha256": pkt_sha}


def record_decision(
    run_dir: Path,
    *,
    item_id: str,
    decision: str,
    decided_by: str,
    approvers_path: Path,
    note: str = "",
    now: datetime | None = None,
) -> dict[str, Any]:
    if decision not in {"approve", "reject"}:
        raise ApprovalError(f"invalid decision '{decision}'; use approve or reject")
    approvers, refused = load_approvers(approvers_path)
    if is_refused_identity(decided_by, refused) or decided_by.strip().lower() not in approvers:
        raise ApprovalError(f"decision refused: '{decided_by}' is not an authorized named human")
    packet = read_json(run_dir / "packet.json")
    valid_ids = {i["item_id"] for i in packet.get("review_items", [])}
    if item_id not in valid_ids:
        raise ApprovalError(f"unknown review item '{item_id}'")
    decisions_path = run_dir / "decisions.json"
    decisions = read_json(decisions_path) if decisions_path.exists() else {}
    entry = {
        "item_id": item_id,
        "decision": decision,
        "decided_by": decided_by.strip().lower(),
        "note": note,
        "decided_at": iso_utc(now) if now else "",
    }
    decisions[item_id] = entry
    write_json(decisions_path, decisions)
    append_event(run_dir / "audit.jsonl", "decision", entry, ts=now)
    return entry


def run_approve(
    run_dir: Path,
    *,
    approver_id: str,
    packet_sha256: str,
    ack_items: int,
    approvers_path: Path,
    policy: dict[str, Any],
    now: datetime | None = None,
) -> dict[str, Any]:
    record = approve_packet(
        run_dir,
        approver_id=approver_id,
        packet_sha256=packet_sha256,
        ack_items=ack_items,
        approvers_path=approvers_path,
        policy=policy,
        now=now,
    )
    write_json(run_dir / "approval.json", record)
    append_event(run_dir / "audit.jsonl", "approval", record, ts=now)
    return record


def run_release(run_dir: Path, *, now: datetime | None = None) -> dict[str, Any]:
    approval = verify_approval(run_dir, now=now)
    result = write_local_release(run_dir, approval)
    append_event(run_dir / "audit.jsonl", "release", result, ts=now)
    return result


def run_verify_trace(run_dir: Path) -> tuple[bool, int, str]:
    return verify_chain(run_dir / "audit.jsonl")
