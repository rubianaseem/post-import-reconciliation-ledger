"""Slice 4 orchestration.

plan():    slice 3 plan (vendored, unchanged) -> Salesforce Lead read -> coverage with Lead + Contact through the vendored
           rig/coverage.py -> stricter numeric profile -> dependency read -> review bundle. Writes only local files.
approve(): named human, full SHA-256 of the reviewed bundle (approval4).
apply():   verify approval -> re-read live schema (as slice 3) -> re-read coverage and dependencies -> REMOVE rows that
           became unsafe, never add a row that was not in the approved plan -> sandbox apply (idempotent, resumable).
           If any re-read is not accepted, nothing is applied (fail closed).
rollback(): slice 1's write-ahead rollback, proven by content hashes.
"""
from __future__ import annotations

import csv
import json
import shutil
from collections import Counter
from datetime import datetime
from pathlib import Path

from ccp import sandbox
from ccp.approval import ApprovalError
from ccp.audit import AuditLog
from ccp.util import decode_bytes, mask_email, parse_csv_text, read_json, sha256_bytes, sha256_file, write_json
from rig import approval3, connectors as C, coverage, pipeline3 as P3

from . import ROOT, S3, approval4, connectors4 as C4, numeric

SEV = {"info": 0, "low": 1, "medium": 2, "high": 3, "blocker": 4}
Q_FIELDS = ["change_id", "row", "record", "property", "code", "severity", "detail", "layer"]


def load_cfg4(state_dir: Path | None = None, root: Path = ROOT) -> dict:
    sd = Path(state_dir) if state_dir else root / ".state"
    cfg3 = P3.load_cfg3(S3, state_dir=sd)
    return {"root": root, "state_dir": sd, "cfg3": cfg3, "conn": cfg3["conn"],
            "policy4": read_json(root / "config" / "policy4.json"), "approvers": read_json(root / "config" / "approvers.json"),
            "local_deps": read_json(S3 / "config" / "portal_dependencies.json")}


def _read4(cfg4, base, now, run_dir: Path, sleep=None, crash_lead_after_page=None) -> dict:
    res = {}
    for kind, b in (("hs_memberships", base), ("hs_contacts", base), ("sf_query", base)):
        res["sf_contact" if kind == "sf_query" else kind] = C.paged(kind, b, cfg4["conn"], {}, now,
                                                                     run_dir / "checkpoints" / f"{kind}.json", sleep)
    res["sf_lead"] = C4.salesforce_leads(base, cfg4["conn"], now, run_dir / "checkpoints" / "sf_lead.json", sleep,
                                         crash_after_page=crash_lead_after_page)
    res["dependencies"] = C4.dependencies(base, cfg4["conn"], now, cfg4["policy4"]["reports_inventory_path"], sleep)
    return res


def _tier(base: str, findings: list[dict]) -> str:
    if base in ("blocked",) or any(f["severity"] == "blocker" for f in findings):
        return "blocked"
    order = ["low", "medium", "high"]
    s = max((SEV[f["severity"]] for f in findings), default=0)
    t = {0: "low", 1: "low", 2: "medium", 3: "high"}[s]
    return order[max(order.index(base) if base in order else 0, order.index(t))]


def plan(csv_path, *, base: str, sandbox_path, out_dir, now: datetime, cfg4: dict, sleep=None, source_label: str = "") -> dict:
    data = Path(csv_path).read_bytes()
    out_dir = Path(out_dir)
    r3 = P3.plan(csv_path, hubspot_base=base, salesforce_base=base, sandbox_path=sandbox_path, out_dir=out_dir / "slice3",
                 now=now, cfg3=cfg4["cfg3"], model=None, sleep=sleep, source_label=source_label)
    s3 = Path(r3["run_dir"])
    run_id = "imp4-" + sha256_bytes(data + r3["run_id"].encode())[:10]
    run_dir = out_dir / run_id
    if run_dir.exists():
        shutil.rmtree(run_dir)
    run_dir.mkdir(parents=True)
    log = AuditLog(run_dir / "trace4.jsonl", clock=lambda: now).append
    (run_dir / "input.csv").write_bytes(data)
    log({"event": "run_started", "input_sha256": sha256_bytes(data), "slice3_run": r3["run_id"]})
    res = _read4(cfg4, base, now, run_dir, sleep)
    ev = {k: r.evidence() for k, r in res.items()}
    write_json(run_dir / "connector_evidence4.json", ev)
    for k, r in res.items():
        log({"event": "connector", "source": k, "verdict": r.verdict, "requests": r.requests, "sleeps": r.sleeps})
    m3 = read_json(s3 / "manifest3.json")
    findings: list[dict] = []
    m4 = {"run_id": run_id, "slice3_run_dir": str(s3), "slice3_run_id": r3["run_id"], "input_sha256": sha256_bytes(data),
          "source_label": source_label, "slice3_tier": r3["tier"]}
    text, _, _ = decode_bytes(data)
    headers, rows = parse_csv_text(text)
    cols = [[r[i] if i < len(r) else "" for r in rows] for i in range(len(headers))]
    ops3 = read_json(s3 / "diff3.json")["ops"]
    held_numeric_cols: list[dict] = []
    mapping = []
    s2 = Path(m3["slice2_run_dir"]) if m3.get("slice2_run_dir") else None
    if s2 and (s2 / "mapping.json").exists():
        mapping = read_json(s2 / "mapping.json")
    snap_props = {p["name"]: p for p in read_json(s3 / "snapshot.json")["properties"]} if (s3 / "snapshot.json").exists() else {}

    # 1. stricter numeric profile (column level; tighten only)
    numeric_hits = numeric.check(mapping, cols, snap_props, cfg4["policy4"]["numeric_min_strict_fit"], cfg4["policy4"]["numeric_properties"])
    held_idx = {h["index"] for h in numeric_hits}
    for h in numeric_hits:
        findings.append({"code": "NUMERIC_PROFILE_NOT_STRICT", "severity": "medium", "row": None, "property": h["target"],
                         "detail": f"column '{h['header']}' is mapped to number property {h['target']} but only {h['strict_fit']:.0%} of its "
                                   f"values are strict numbers (e.g. {', '.join(repr(e) for e in h['examples'])}); column not imported, held for review"})
    mapping4 = []
    for d in mapping:
        d = dict(d)
        if d["index"] in held_idx:
            d.update(status="held", reason="NUMERIC_PROFILE_NOT_STRICT")
        mapping4.append(d)
    write_json(run_dir / "mapping4.json", mapping4)
    write_json(run_dir / "numeric_profile.json", {"min_strict_fit": cfg4["policy4"]["numeric_min_strict_fit"], "held_columns": numeric_hits})
    held_targets = {h["target"] for h in numeric_hits}

    # 2. coverage with Salesforce Lead + Contact (vendored rig/coverage.py)
    cov_reads = ["sf_contact", "sf_lead", "hs_memberships", "hs_contacts"]
    bad = [f"{k} {res[k].verdict}" for k in cov_reads if not res[k].accepted]
    inputs = None if bad else {"hs_contacts": res["hs_contacts"].data, "memberships": res["hs_memberships"].data,
                               "sf_records": list(res["sf_contact"].data) + list(res["sf_lead"].data)}
    state = sandbox.load(sandbox_path)
    cov = coverage.check(headers, rows, mapping, state["records"], inputs, cfg4["policy4"]["optout_property"], ", ".join(bad))
    already = set(m3.get("held_rows_slice3") or [])
    for f in cov["findings"]:
        if f["severity"] == "high" and f["row"] not in already:
            findings.append(dict(f, layer="lead_coverage"))
    write_json(run_dir / "coverage_plan.json", {"verified": inputs is not None, "unverified_because": bad, "stats": cov["stats"],
                                                "lead_records": len(res["sf_lead"].data or []) if res["sf_lead"].accepted else None,
                                                "contact_records": len(res["sf_contact"].data or []) if res["sf_contact"].accepted else None})

    # 3. dependencies through the connector
    dep = res["dependencies"]
    local = cfg4["local_deps"]["dependencies"]
    dep_info = {"verdict": dep.verdict, "detail": dep.detail, "local_file_ids": sorted(d["id"] for d in local)}
    if not dep.accepted:
        findings.append({"code": "DEPENDENCIES_UNVERIFIED", "severity": "blocker", "row": None, "property": None,
                         "detail": f"workflow/list/report dependencies could not be read ({dep.verdict}: {dep.detail}); plan held"})
    else:
        src_ids = {d["id"] for d in dep.data}
        loc_ids = {d["id"] for d in local}
        new = sorted(src_ids - loc_ids)
        gone = sorted(loc_ids - src_ids)
        dep_info.update(source_ids=sorted(src_ids), new_since_local_file=new, missing_at_source=gone)
        local_props = {ref["property"] for d in local for ref in d.get("references", [])}
        for d in dep.data:
            if d["id"] in new:
                props = sorted({r["property"] for r in d["references"]})
                findings.append({"code": "DEPENDENCY_NEW_SINCE_LOCAL_FILE", "severity": "medium", "row": None,
                                 "property": ",".join(props),
                                 "detail": f"{d['type']} {d['id']} '{d['name']}' exists at the source but not in the reviewed local file; "
                                           f"references {', '.join(props)}"})
        for g in gone:
            findings.append({"code": "DEPENDENCY_MISSING_AT_SOURCE", "severity": "low", "row": None, "property": None,
                             "detail": f"{g} is in the reviewed local file but not at the source"})
    write_json(run_dir / "dependencies.json", dict(dep_info, dependencies=dep.data if dep.accepted else None))

    # ops: slice 3 ops minus coverage holds, minus held numeric columns
    cov_held = {f["row"] for f in cov["findings"] if f["severity"] == "high" and f["row"]}
    ops4 = []
    for o in ops3:
        if o["row"] in cov_held:
            continue
        o = json.loads(json.dumps(o))
        if o["kind"] == "create_record":
            for t in held_targets:
                o["after"].pop(t, None)
        elif o.get("property") in held_targets:
            continue
        ops4.append(o)
    blocked = r3["tier"] == "blocked" or not dep.accepted
    tier = "blocked" if blocked else _tier(r3["tier"], findings)
    write_json(run_dir / "diff4.json", {"ops": ops4, "slice3_ops": len(ops3), "held_rows_coverage": sorted(cov_held),
                                        "held_numeric_columns": sorted(held_targets), "approved_rows": sorted({o["row"] for o in ops4})})
    return _finish(run_dir, m4, findings, ops4, rows, mapping, tier, log, cfg4, s3)


def _finish(run_dir, m4, findings, ops4, rows, mapping, tier, log, cfg4, s3):
    write_json(run_dir / "findings4.json", findings)
    review = []
    q3 = s3 / "review_queue3.csv"
    if q3.exists():
        with open(q3, encoding="utf-8") as fh:
            review += [dict(q) for q in csv.DictReader(fh)]
    emails = {}
    ei = next((d["index"] for d in mapping if d.get("target") == "email" and d.get("status") == "mapped"), None)
    if ei is not None:
        emails = {n: mask_email(r[ei]) for n, r in enumerate(rows, 1) if ei < len(r)}
    for f in findings:
        if SEV[f["severity"]] >= SEV["medium"]:
            review.append({"change_id": m4["run_id"], "row": f["row"] or "", "record": emails.get(f["row"], "") if f["row"] else "",
                           "property": f["property"] or "", "code": f["code"], "severity": f["severity"], "detail": f["detail"], "layer": "slice4"})
    with open(run_dir / "review_queue4.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=Q_FIELDS, extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        w.writerows(review)
    m4.update(tier=tier, review_items=len(review), ops4=len(ops4), approved_rows=sorted({o["row"] for o in ops4}),
              codes4=dict(Counter(f["code"] for f in findings)))
    write_json(run_dir / "manifest4.json", m4)
    _packet(run_dir, m4, findings, review)
    b = approval4.build(run_dir, cfg4["root"])
    log({"event": "planned", "tier": tier, "review_items": len(review), "ops4": len(ops4)})
    return {"run_id": m4["run_id"], "run_dir": str(run_dir), "tier": tier, "review_items": len(review), "ops4": len(ops4),
            "approved_rows": m4["approved_rows"], "findings4": findings, "slice3_run_dir": str(s3),
            "bundle4_sha256": sha256_file(run_dir / approval4.BUNDLE4)}


def _packet(run_dir, m4, findings, review):
    ev = read_json(run_dir / "connector_evidence4.json")
    L = [f"# Review packet {m4['run_id']} (slice 4)", "", "SYNTHETIC DEMO DATA. No CRM writes by this tool.", "",
         f"Risk tier: **{m4['tier']}** (slice 3 tier {m4['slice3_tier']}). Review items: {m4['review_items']}. "
         f"Rows in the plan: {m4['approved_rows']}.", "",
         "## Slice 4 reads (Salesforce Lead, Salesforce Contact, inclusion memberships, HubSpot contacts, dependencies)", "",
         "| source | verdict | records | requests | detail |", "|---|---|---|---|---|"]
    for k, e in ev.items():
        L.append(f"| {k} | {e['verdict']} | {e['records']} | {e['requests']} | {e['detail'][:90]} |")
    rows = [f for f in findings if SEV[f["severity"]] >= 2]
    if rows:
        L += ["", "## Slice 4 findings", ""] + [
            f"- {f['code']} ({f['severity']}){' row ' + str(f['row']) if f['row'] else ''}: {f['detail']}" for f in rows[:40]]
    L += ["", "Slice 3's packet is in slice3/<run>/review_packet3.md and is part of this bundle.", "",
          "Apply re-reads coverage and dependencies and can only remove rows from this plan, never add.", "",
          "Approve with: python agent.py approve <run_dir> --approver <your-id> --sha256 <review_bundle4.json sha256> --ack-items N"]
    (run_dir / "review_packet4.md").write_text("\n".join(L) + "\n", encoding="utf-8")


def apply(run_dir, *, base: str, sandbox_path, now: datetime, cfg4: dict, sleep=None, crash_after=None,
          crash_lead_after_page=None) -> dict:
    run_dir = Path(run_dir)
    log = AuditLog(run_dir / "trace4.jsonl", clock=lambda: now).append
    try:
        rec = approval4.verify(run_dir, now, cfg4)
    except ApprovalError as exc:
        log({"event": "apply_refused", "reason": str(exc)[:140]})
        raise
    m4 = read_json(run_dir / "manifest4.json")
    s3 = Path(m4["slice3_run_dir"])
    # live schema re-read, as slice 3 does
    snap = read_json(s3 / "snapshot.json")
    live = C.hubspot_properties(base, cfg4["conn"], {"last_properties": None}, now, sleep)
    if not live.accepted or approval3.props_fingerprint(live.data) != approval3.props_fingerprint(snap["properties"]):
        why = f"live schema re-read {live.verdict}" if not live.accepted else "live schema differs from the reviewed snapshot"
        log({"event": "apply_refused", "reason": why})
        raise ApprovalError(f"LIVE_SCHEMA_CHANGED_SINCE_REVIEW: {why}; re-plan and re-approve")
    rr = run_dir / "apply_reads"
    res = _read4(cfg4, base, now, rr, sleep, crash_lead_after_page=crash_lead_after_page)
    ev = {k: r.evidence() for k, r in res.items()}
    write_json(run_dir / "apply_evidence.json", ev)
    for k, r in res.items():
        log({"event": "apply_reread", "source": k, "verdict": r.verdict})
    bad = [f"{k} {res[k].verdict}" for k in ("sf_contact", "sf_lead", "hs_memberships", "hs_contacts", "dependencies") if not res[k].accepted]
    d4 = read_json(run_dir / "diff4.json")
    ops = d4["ops"]
    approved_rows = set(d4["approved_rows"])
    if bad:
        out = {"status": "HELD_UNVERIFIED", "reason": ", ".join(bad), "applied": 0, "removed_at_apply": {}, "applied_rows": []}
        write_json(run_dir / "apply_result.json", out)
        log({"event": "apply_held_unverified", "reason": out["reason"]})
        return out
    text, _, _ = decode_bytes((run_dir / "input.csv").read_bytes())
    headers, rows = parse_csv_text(text)
    mapping = read_json(run_dir / "mapping4.json")
    done_rows = _applied_rows(run_dir, sandbox_path, ops)
    state = _plan_time_view(run_dir, sandbox_path)
    inputs = {"hs_contacts": res["hs_contacts"].data, "memberships": res["hs_memberships"].data,
              "sf_records": list(res["sf_contact"].data) + list(res["sf_lead"].data)}
    cov = coverage.check(headers, rows, mapping, state["records"], inputs, cfg4["policy4"]["optout_property"])
    unsafe = {f["row"]: f["code"] for f in cov["findings"] if f["severity"] == "high" and f["row"]}
    # removals are sticky: a row removed by an earlier pass of this run stays removed on resume or replay
    prev_res = read_json(run_dir / "apply_result.json") if (run_dir / "apply_result.json").exists() else {}
    sticky = {int(k): v for k, v in (prev_res.get("removed_at_apply") or {}).items()}
    for k, v in sticky.items():
        unsafe.setdefault(k, v)
    final = [o for o in ops if o["row"] not in unsafe or o["row"] in done_rows]
    removed = {str(o["row"]): unsafe[o["row"]] for o in ops if o["row"] in unsafe}
    assert {o["row"] for o in final} <= approved_rows, "apply may only remove rows from the approved plan"
    m3 = read_json(s3 / "manifest3.json")
    m2 = read_json(Path(m3["slice2_run_dir"]) / "manifest.json")
    log({"event": "apply_started", "approved_by": rec["approver"], "ops": len(final), "removed": removed})
    try:
        sbres = sandbox.apply(run_dir, sandbox_path, final, m2, rec["bundle_sha256"], log, crash_after=crash_after)
    except sandbox.SandboxError as exc:
        log({"event": "apply_refused", "reason": str(exc)[:140]})
        raise
    out = {"status": "DONE", "applied": sbres["applied"], "skipped": sbres["skipped"], "removed_at_apply": removed,
           "applied_rows": sorted({o["row"] for o in final}), "post_check": sbres["post_check"]}
    if prev_res.get("removed_at_apply"):
        out["removed_at_apply"] = dict(prev_res["removed_at_apply"], **removed)
    write_json(run_dir / "apply_result.json", out)
    log({"event": "applied", "applied": out["applied"], "removed": out["removed_at_apply"]})
    return out


def _applied_rows(run_dir: Path, sandbox_path, ops: list[dict]) -> set:
    """Rows whose ops were already written by an earlier, crashed pass of this run (resume must not undo them)."""
    rb = Path(run_dir) / "rollback_bundle.json"
    if not rb.exists():
        return set()
    m4 = read_json(Path(run_dir) / "manifest4.json")
    m3 = read_json(Path(m4["slice3_run_dir"]) / "manifest3.json")
    m2 = read_json(Path(m3["slice2_run_dir"]) / "manifest.json")
    done = sandbox.applied_ids(sandbox.load(sandbox_path), m2["run_id"])
    return {o["row"] for o in ops if o["op_id"] in done}


def _plan_time_view(run_dir: Path, sandbox_path) -> dict:
    """The sandbox as it was before this run applied anything, so a resume judges rows exactly as the first pass did."""
    import copy
    rb = Path(run_dir) / "rollback_bundle.json"
    state = sandbox.load(sandbox_path)
    if not rb.exists():
        return state
    pre = read_json(rb)["pre_state"]["records"]
    recs = dict(state["records"])
    for e, rec in pre.items():
        if rec is None:
            recs.pop(e, None)
        else:
            recs[e] = copy.deepcopy(rec)
    return dict(state, records=recs)


def rollback(run_dir, *, sandbox_path, now: datetime) -> dict:
    log = AuditLog(Path(run_dir) / "trace4.jsonl", clock=lambda: now).append
    return sandbox.rollback(run_dir, sandbox_path, log)
