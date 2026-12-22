"""Local release writer only. Never writes to any CRM, never deletes, never sends."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from .util import read_json, write_csv_safe, write_json


def write_local_release(run_dir: Path, approval: dict[str, Any]) -> dict[str, Any]:
    packet = read_json(run_dir / "packet.json")
    decisions = read_json(run_dir / "decisions.json") if (run_dir / "decisions.json").exists() else {}
    out_dir = run_dir / "released"
    out_dir.mkdir(parents=True, exist_ok=True)
    imp_id = packet["import_id"]

    approved_props = []
    rejected_props = []
    for p in packet.get("proposals", []):
        d = decisions.get(p["proposal_id"], {})
        entry = dict(p)
        entry["decision"] = d.get("decision", "missing")
        entry["decided_by"] = d.get("decided_by", "")
        entry["note"] = d.get("note", "")
        if d.get("decision") == "approve":
            approved_props.append(entry)
        else:
            rejected_props.append(entry)

    bundle = {
        "import_id": imp_id,
        "local_only": True,
        "crm_writes_performed": False,
        "packet_sha256": approval["packet_sha256"],
        "approved_by": approval["approver_id"],
        "approved_at": approval["approved_at"],
        "incidents": packet.get("incidents", []),
        "approved_proposals": approved_props,
        "rejected_proposals": rejected_props,
        "replayed_idempotency_keys": packet.get("replayed_idempotency_keys", 0),
        "dead_letters": packet.get("dead_letters", []),
    }
    json_path = out_dir / f"reconciliation_{imp_id}.json"
    write_json(json_path, bundle)

    csv_path = out_dir / f"rollback_plan_{imp_id}.csv"
    write_csv_safe(
        csv_path,
        ["proposal_id", "action", "priority", "record_id", "email", "field", "current_value", "proposed_value", "reason"],
        approved_props,
    )

    md_lines = [
        f"# Post-Import Reconciliation Release: {imp_id}",
        "",
        f"- Approved by: `{approval['approver_id']}` at `{approval['approved_at']}`",
        f"- Packet SHA-256: `{approval['packet_sha256']}`",
        "- CRM writes performed: `false` (local files only)",
        f"- Incidents recorded: {len(packet.get('incidents', []))}",
        f"- Approved remediation proposals: {len(approved_props)}",
        f"- Rejected proposals: {len(rejected_props)}",
        "",
        "## Approved proposals",
        "",
    ]
    if approved_props:
        md_lines.append("| Proposal | Action | Record | Field | Current | Proposed |")
        md_lines.append("|---|---|---|---|---|---|")
        for p in approved_props:
            md_lines.append(
                f"| {p['proposal_id']} | {p['action']} | {p['record_id']} | {p['field']} | `{p['current_value']}` | `{p['proposed_value']}` |"
            )
    else:
        md_lines.append("None.")
    md_path = out_dir / f"review_summary_{imp_id}.md"
    md_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")

    return {
        "json": str(json_path),
        "csv": str(csv_path),
        "md": str(md_path),
        "approved_count": len(approved_props),
        "rejected_count": len(rejected_props),
    }
