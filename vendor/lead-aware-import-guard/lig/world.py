"""Builds the local fixture world (SYNTHETIC DATA) from sandbox records, Salesforce Lead/Contact rows, the inclusion list
and the dependency definitions. Used by run_demo.py, agent.py and the eval harness."""
from __future__ import annotations

import csv
from datetime import datetime
from pathlib import Path

from ccp.util import read_json

from . import ROOT, S3
from .fixtures4 import World, split_sf

SANDBOX_SEED = S3 / "vendor" / "crm-import-failclosed-gate" / "sample_sandbox_crm.json"


def rows_from(path) -> list[dict]:
    lines = [ln for ln in Path(path).read_text(encoding="utf-8").splitlines() if not ln.startswith("#")]
    return list(csv.DictReader(lines))


def hs_index(sandbox: dict) -> tuple[list[dict], dict]:
    emails = sorted(sandbox["records"])
    hs = [{"id": str(9000 + i), "properties": {"email": e}, "updatedAt": "2026-11-20T10:00:00Z"} for i, e in enumerate(emails)]
    return hs, {c["properties"]["email"]: c["id"] for c in hs}


def memberships_for(ids: dict, inclusion: list[str]) -> list[dict]:
    return [{"recordId": ids[e.strip().lower()], "membershipTimestamp": "2026-11-15T08:00:00Z"} for e in inclusion if e.strip().lower() in ids]


def local_dependencies() -> list[dict]:
    return read_json(S3 / "config" / "portal_dependencies.json")["dependencies"]


def build(now: datetime, sandbox: dict, sf_records: list[dict], inclusion: list[str], deps: list[dict] | None = None) -> World:
    cts, lds = split_sf(sf_records, now)
    hs, ids = hs_index(sandbox)
    deps = local_dependencies() if deps is None else deps
    return World(now, sandbox["properties"], sf_contacts=cts, sf_leads=lds, hs_contacts=hs, memberships=memberships_for(ids, inclusion),
                 workflows=[d for d in deps if d["type"] == "workflow"], lists=[d for d in deps if d["type"] == "list"],
                 reports=[d for d in deps if d["type"] == "report"])


def sample_sf() -> list[dict]:
    return [{"object": r["object"], "Email": r["Email"], "HasOptedOutOfEmail": r["HasOptedOutOfEmail"].lower() == "true",
             "IsConverted": r.get("IsConverted", "false").lower() == "true"} for r in rows_from(ROOT / "sample_salesforce_records.csv")]


def sample_inclusion() -> list[str]:
    return [r["email"] for r in rows_from(ROOT / "sample_inclusion_list.csv")]
