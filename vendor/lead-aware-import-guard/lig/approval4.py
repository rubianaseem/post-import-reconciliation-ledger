"""Slice 4 approval: a named human approves the SHA-256 of review_bundle4.json; enforced in code.

review_bundle4.json lists the SHA-256 of every slice 4 file the reviewer sees (manifest, slice 3 manifest, connector
evidence for the Lead, Contact and dependency reads, numeric profile, coverage at plan, dependency diff, diff4, review
queue, packet, input), slice 3's review_bundle3.json, and the source and config that decide the outcome: lig/*.py,
config/*.json, vendor/VENDOR.sha256 and every vendored rig/*.py. Rules:
  - named human from config/approvers.json; agent, model and service identities refused; approver max tier enforced
  - full 64-character hash matching the file on disk; --ack-items must equal the review item count
  - every listed file re-hashed at approval AND at apply
  - approvals expire after approval_ttl_hours; held or blocked plans cannot be approved
There is no auto-approve flag and no code path that applies without verify().
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from pathlib import Path

from ccp.approval import ApprovalError, _is_agent
from ccp.util import parse_dt, read_json, sha256_file, write_json

from . import ROOT, S3

BUNDLE4 = "review_bundle4.json"
RUN_FILES4 = ["manifest4.json", "connector_evidence4.json", "numeric_profile.json", "coverage_plan.json", "dependencies.json",
              "findings4.json", "diff4.json", "review_queue4.csv", "review_packet4.md", "input.csv", "mapping4.json"]
RANK = {"low": 0, "medium": 1, "high": 2, "blocked": 99, "held": 99}


def source_files(root: Path = ROOT) -> list[str]:
    return sorted([f"lig/{p.name}" for p in (root / "lig").glob("*.py")] + [f"config/{p.name}" for p in (root / "config").glob("*.json")]
                  + ["vendor/VENDOR.sha256"] + [f"vendor/recurring-crm-import-guard/rig/{p.name}" for p in (S3 / "rig").glob("*.py")])


def build(run_dir: Path, root: Path = ROOT) -> dict:
    run_dir = Path(run_dir)
    m4 = read_json(run_dir / "manifest4.json")
    files = {n: sha256_file(run_dir / n) for n in RUN_FILES4 if (run_dir / n).exists()}
    s3 = Path(m4["slice3_run_dir"])
    if (s3 / "review_bundle3.json").exists():
        files["slice3/review_bundle3.json"] = sha256_file(s3 / "review_bundle3.json")
    if (s3 / "manifest3.json").exists():
        files["slice3/manifest3.json"] = sha256_file(s3 / "manifest3.json")
    b = {"run_id": m4["run_id"], "risk_tier": m4["tier"], "review_items": m4["review_items"], "files": files,
         "sources": {n: sha256_file(root / n) for n in source_files(root)}}
    write_json(run_dir / BUNDLE4, b)
    return b


def _check(run_dir: Path, root: Path) -> dict:
    b = read_json(run_dir / BUNDLE4)
    m4 = read_json(run_dir / "manifest4.json")
    s3 = Path(m4["slice3_run_dir"])
    for n, h in b["files"].items():
        p = (s3 / n.split("/", 1)[1]) if n.startswith("slice3/") else run_dir / n
        if not p.exists() or sha256_file(p) != h:
            raise ApprovalError(f"reviewed file {n} changed or is missing; approval is void, re-run the plan")
    for n, h in b["sources"].items():
        if not (root / n).exists() or sha256_file(root / n) != h:
            raise ApprovalError(f"source or config {n} changed since the plan; approval is void, re-run the plan")
    return b


def approve(run_dir, sha256: str, approver: str, now: datetime, cfg4: dict, ack_items: int, root: Path = ROOT) -> dict:
    run_dir = Path(run_dir)
    approvers = cfg4["approvers"]
    if _is_agent(approver, approvers.get("blocked_identities", [])):
        raise ApprovalError(f"'{approver}' is an agent, model or service identity and can never approve")
    who = approvers.get("approvers", {}).get(approver)
    if not who:
        raise ApprovalError(f"unknown approver '{approver}'; approvers are named humans in config/approvers.json")
    if not re.fullmatch(r"[0-9a-f]{64}", sha256 or ""):
        raise ApprovalError("approval needs the full 64-character SHA-256 of review_bundle4.json")
    if sha256_file(run_dir / BUNDLE4) != sha256:
        raise ApprovalError("hash does not match review_bundle4.json on disk; review the current bundle and use its hash")
    b = _check(run_dir, root)
    if b["risk_tier"] in ("blocked", "held"):
        raise ApprovalError(f"{b['risk_tier']} plans cannot be approved; fix the cause and re-plan")
    if RANK[b["risk_tier"]] > RANK[who["max_tier"]]:
        raise ApprovalError(f"{approver} may approve up to tier {who['max_tier']}, this plan is {b['risk_tier']}")
    if int(ack_items) != int(b["review_items"]):
        raise ApprovalError(f"--ack-items {ack_items} does not match the {b['review_items']} review items; read the queue first")
    rec = {"run_id": b["run_id"], "approver": approver, "name": who["name"], "bundle_sha256": sha256,
           "approved_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
           "expires_at": (now + timedelta(hours=cfg4["policy4"]["approval_ttl_hours"])).strftime("%Y-%m-%dT%H:%M:%SZ")}
    write_json(run_dir / "approval4.json", rec)
    s3 = Path(read_json(run_dir / "manifest4.json")["slice3_run_dir"])
    if (s3 / "snapshot.json").exists():
        write_json(Path(cfg4["state_dir"]) / "schema_baseline.json",
                   {"properties": read_json(s3 / "snapshot.json")["properties"], "from_run": b["run_id"], "approved_by": approver})
    return rec


def verify(run_dir, now: datetime, cfg4: dict, root: Path = ROOT) -> dict:
    run_dir = Path(run_dir)
    p = run_dir / "approval4.json"
    if not p.exists():
        raise ApprovalError("no approval on file; a named human must approve review_bundle4.json first")
    rec = read_json(p)
    if now > parse_dt(rec["expires_at"]):
        raise ApprovalError("approval expired; re-plan and re-approve")
    if sha256_file(run_dir / BUNDLE4) != rec["bundle_sha256"]:
        raise ApprovalError("review_bundle4.json changed after approval; approval is void")
    _check(run_dir, root)
    return rec
