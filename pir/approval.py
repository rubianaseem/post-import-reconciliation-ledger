"""Hash-bound named-human approval gate. No auto-approve flag anywhere."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .util import iso_utc, parse_dt, read_json, sha256_file

HEX64 = re.compile(r"^[0-9a-f]{64}$")


class ApprovalError(Exception):
    pass


def load_approvers(config_path: Path) -> tuple[dict[str, dict[str, Any]], list[str]]:
    doc = read_json(config_path)
    approvers = {a["id"].strip().lower(): a for a in doc.get("approvers", [])}
    patterns = [p.strip().lower() for p in doc.get("refused_patterns", [])]
    return approvers, patterns


def is_refused_identity(approver_id: str, patterns: list[str]) -> bool:
    low = (approver_id or "").strip().lower()
    if not low:
        return True
    tokens = re.split(r"[^a-z0-9]+", low)
    for pat in patterns:
        if pat in tokens or (len(pat) >= 4 and pat in low):
            return True
    return False


def approve_packet(
    run_dir: Path,
    *,
    approver_id: str,
    packet_sha256: str,
    ack_items: int,
    approvers_path: Path,
    policy: dict[str, Any],
    now: datetime | None = None,
) -> dict[str, Any]:
    packet_path = run_dir / "packet.json"
    decisions_path = run_dir / "decisions.json"
    if not packet_path.exists():
        raise ApprovalError("packet.json not found in run directory")

    actual_sha = sha256_file(packet_path)
    if not HEX64.match((packet_sha256 or "").strip().lower()):
        raise ApprovalError("full 64-character lowercase SHA-256 of packet.json is required")
    if packet_sha256.strip().lower() != actual_sha:
        raise ApprovalError(f"packet SHA-256 mismatch: provided {packet_sha256[:12]} != actual {actual_sha[:12]}")

    approvers, refused = load_approvers(approvers_path)
    aid = (approver_id or "").strip().lower()
    if is_refused_identity(aid, refused):
        raise ApprovalError(f"approval refused: '{approver_id}' is an agent, model or service identity and can never approve")
    if aid not in approvers:
        raise ApprovalError(f"approval refused: '{approver_id}' is not in config/approvers.json")

    packet = read_json(packet_path)

    if packet.get("blockers"):
        codes = ", ".join(b["code"] for b in packet["blockers"])
        raise ApprovalError(f"approval refused due to blockers: {codes}")

    items = packet.get("review_items", [])
    if int(ack_items) != len(items):
        raise ApprovalError(f"approval refused: --ack-items {ack_items} != review item count {len(items)}")

    has_high = any(i.get("severity") in {"critical", "high"} for i in packet.get("incidents", []))
    max_tier = approvers[aid].get("max_tier", "low")
    rank = {"low": 0, "medium": 1, "high": 2}
    needed = 2 if has_high else (1 if items else 0)
    if rank.get(max_tier, -1) < needed:
        raise ApprovalError(f"approval refused: '{approver_id}' max_tier '{max_tier}' cannot approve high/critical incidents")

    decisions = read_json(decisions_path) if decisions_path.exists() else {}
    undecided = [it["item_id"] for it in items if it["item_id"] not in decisions or decisions[it["item_id"]].get("decision") not in {"approve", "reject"}]
    if undecided:
        raise ApprovalError(f"approval refused: undecided review items: {', '.join(undecided)}")

    src_dir_str = packet.get("source_dir", "")
    if src_dir_str:
        from . import ROOT as _REPO_ROOT
        src_dir = Path(src_dir_str)
        if not src_dir.is_absolute():
            src_dir = _REPO_ROOT / src_dir
        for name, expected_h in packet.get("input_hashes", {}).items():
            if name.startswith("slice4/"):
                continue
            fp = src_dir / name
            if not fp.exists() or sha256_file(fp) != expected_h:
                raise ApprovalError(f"approval refused: input file '{name}' changed or missing since plan")

    ts = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    ttl_h = int(policy.get("approval_ttl_hours", 24))
    return {
        "import_id": packet["import_id"],
        "approver_id": aid,
        "approver_name": approvers[aid]["name"],
        "packet_sha256": actual_sha,
        "decisions_sha256": sha256_file(decisions_path) if decisions_path.exists() else "",
        "ack_items": len(items),
        "approved_at": iso_utc(ts),
        "expires_at": iso_utc(ts + timedelta(hours=ttl_h)),
    }


def verify_approval(run_dir: Path, now: datetime | None = None) -> dict[str, Any]:
    approval_path = run_dir / "approval.json"
    packet_path = run_dir / "packet.json"
    decisions_path = run_dir / "decisions.json"
    if not approval_path.exists():
        raise ApprovalError("approval.json missing; run approve first")
    approval = read_json(approval_path)
    actual_sha = sha256_file(packet_path)
    if approval.get("packet_sha256") != actual_sha:
        raise ApprovalError("approval void: packet.json was edited after approval")
    if approval.get("decisions_sha256") and (not decisions_path.exists() or sha256_file(decisions_path) != approval["decisions_sha256"]):
        raise ApprovalError("approval void: decisions.json was edited after approval")
    ts = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    exp = parse_dt(str(approval.get("expires_at", "")))
    if exp is None or ts > exp:
        raise ApprovalError(f"approval expired at {approval.get('expires_at', 'unknown')}")
    return approval
