"""Eval harness for slice 4. SYNTHETIC DATA. Deterministic; approvals in the harness are a scripted oracle standing in for
a named human, not a person.

Lanes
  slice3        slice 3 as shipped (recurring-crm-import-guard, vendored), on the object-aware fixture: its SOQL says
                FROM Contact, so it sees Contact records only
  slice3_lead   slice 3 plus the Lead read, nothing else (isolates change a)
  slice4        slice 3 + Lead read + stricter numeric profile + dependency connector + remove-only apply re-read
  replan        slice 4 plan, then at apply time a fresh plan on T1 data is used instead (re-planning without a new
                approval); shows why execution must only remove
"""
from __future__ import annotations

import hashlib
import json
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path

import lig  # noqa: F401
from ccp.approval import ApprovalError
from ccp.util import parse_dt, read_json
from rig import approval3, pipeline3 as P3

from lig import ROOT, S3, approval4
from lig import fixtures4 as F4
from lig import pipeline4 as P4
from lig import world as W

HERE = Path(__file__).resolve().parent
T0 = parse_dt("2026-12-15T09:00:00Z")
T1 = parse_dt("2026-12-15T14:00:00Z")
NUM_PROPS = {"annual_revenue", "numemployees"}
FAULT_SCRIPT = {
    "429_retry_after_2": {"status": 429, "retry_after": 2}, "429_retry_after_1": {"status": 429, "retry_after": 1},
    "429_retry_after_600": {"status": 429, "retry_after": 600}, "503": {"status": 503}, "ok": {},
    "bad_json": {"body": "bad_json"}, "stale_date": {"date_min": -120}, "future_modstamp": {"future": True},
    "truncated": {"truncated": True}, "missing_optout_field": {"drop_optout": True}, "403": {"status": 403},
}


def lock_status() -> dict:
    lock = read_json(HERE / "cases_v4.lock.json")
    out = {}
    for n, h in lock["files"].items():
        out[n] = hashlib.sha256((HERE / "cases_v4" / n).read_bytes()).hexdigest() == h
    out["builder"] = hashlib.sha256((HERE / "build_cases_v4.py").read_bytes()).hexdigest() == lock["builder_sha256"]
    return out


def fresh_box(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(W.SANDBOX_SEED, path)
    return path


def make_world(case: dict, now: datetime, deps=None) -> F4.World:
    sb = read_json(W.SANDBOX_SEED)
    w = W.build(now, sb, case.get("sf_records", []), case.get("inclusion", []), deps)
    if case["family"] == "dependency":
        w.workflows, w.lists, w.reports = case["workflows"], case["lists"], case["reports"]
    return w


def apply_t1(w: F4.World, case: dict, sb: dict):
    ch = case.get("changes_t1") or {}
    cts, lds = F4.split_sf(ch.get("sf_records_add", []), T1)
    w.sf_contacts += cts
    w.sf_leads += lds
    _, ids = W.hs_index(sb)
    for e in ch.get("inclusion_remove", []):
        w.memberships = [m for m in w.memberships if m["recordId"] != ids.get(e)]
    w.memberships += W.memberships_for(ids, ch.get("inclusion_add", []))
    if ch.get("lead_read_fault") == "503_persistent":
        w.flags["sf_lead"] = {"status": 503}


def rows_of(ops) -> set[int]:
    return {int(o["row"]) for o in ops}


def run_slice3(case_csv: Path, w: F4.World, work: Path, now, box: Path, lead_union=False) -> dict:
    cfg3 = P3.load_cfg3(S3, state_dir=work / "state3")
    with F4.FixtureServer(w) as srv:
        r = P3.plan(case_csv, hubspot_base=srv.url, salesforce_base=srv.url, sandbox_path=box, out_dir=work / "s3", now=now,
                    cfg3=cfg3, sleep=lambda s: None)
        rd = Path(r["run_dir"])
        ops = read_json(rd / "diff3.json")["ops"]
        m3 = read_json(rd / "manifest3.json")
        s2 = Path(m3["slice2_run_dir"]) if m3.get("slice2_run_dir") else None
        mapping = read_json(s2 / "mapping.json") if s2 and (s2 / "mapping.json").exists() else []
        imported = rows_of(ops)
        if lead_union and r["tier"] != "blocked":
            from rig import coverage
            from ccp import sandbox
            from ccp.util import decode_bytes, parse_csv_text
            lead = F4_lead_read(srv.url, cfg3, now, work)
            if not lead.accepted:
                imported = set()
            else:
                ev = read_json(rd / "connector_evidence.json")
                ok = all(ev[k]["verdict"] in ("OK", "OK_RESUMED", "OK_NOT_MODIFIED", "OK_SCHEMA_CHANGED") for k in ("sf_query", "hs_memberships", "hs_contacts"))
                if not ok:
                    imported = set()
                else:
                    from rig import connectors as C
                    mem = C.paged("hs_memberships", srv.url, cfg3["conn"], {}, now, work / "cp_m.json", lambda s: None)
                    hs = C.paged("hs_contacts", srv.url, cfg3["conn"], {}, now, work / "cp_h.json", lambda s: None)
                    ct = C.paged("sf_query", srv.url, cfg3["conn"], {}, now, work / "cp_c.json", lambda s: None)
                    text, _, _ = decode_bytes(case_csv.read_bytes())
                    headers, rows = parse_csv_text(text)
                    inputs = {"hs_contacts": hs.data, "memberships": mem.data, "sf_records": list(ct.data) + list(lead.data)}
                    cov = coverage.check(headers, rows, mapping, sandbox.load(box)["records"], inputs, "hs_email_optout")
                    imported -= {f["row"] for f in cov["findings"] if f["severity"] == "high" and f["row"]}
        applied = None
        if r["tier"] != "blocked":
            try:
                approval3.approve(rd, r["bundle3_sha256"], "rubia", now, cfg3, r["review_items"])
                P3.apply(rd, sandbox_path=box, now=now, cfg3=cfg3, hubspot_base=srv.url, sleep=lambda s: None)
                applied = imported
            except Exception as exc:  # noqa: BLE001
                applied = f"refused: {type(exc).__name__}"
    return {"imported": imported, "applied": applied, "mapping": mapping, "review": r["review_items"], "tier": r["tier"], "run_dir": rd}


def F4_lead_read(base, cfg3, now, work):
    from lig import connectors4 as C4
    return C4.salesforce_leads(base, cfg3["conn"], now, work / "cp_lead.json", lambda s: None)


def run_slice4(case_csv: Path, w: F4.World, work: Path, now, box: Path, approve=True) -> dict:
    cfg4 = P4.load_cfg4(state_dir=work / "state4")
    with F4.FixtureServer(w) as srv:
        r = P4.plan(case_csv, base=srv.url, sandbox_path=box, out_dir=work / "s4", now=now, cfg4=cfg4, sleep=lambda s: None)
        rd = Path(r["run_dir"])
        mapping = read_json(rd / "mapping4.json")
        imported = set(r["approved_rows"])
        out = {"imported": imported, "mapping": mapping, "review": r["review_items"], "tier": r["tier"], "run_dir": rd,
               "findings": r["findings4"], "srv_url": None}
    return dict(out, cfg4=cfg4, approved_rows=r["approved_rows"])


def apply_slice4(rd: Path, w: F4.World, now, box: Path, cfg4, approve_at=None) -> dict:
    with F4.FixtureServer(w) as srv:
        try:
            if approve_at is not None:
                b = read_json(rd / "review_bundle4.json")
                from ccp.util import sha256_file
                approval4.approve(rd, sha256_file(rd / "review_bundle4.json"), "rubia", approve_at, cfg4, b["review_items"])
            return P4.apply(rd, base=srv.url, sandbox_path=box, now=now, cfg4=cfg4, sleep=lambda s: None)
        except ApprovalError as exc:
            return {"status": f"refused: {exc}", "applied_rows": []}


def wrong_maps(mapping, truth_cols) -> list[str]:
    bad = []
    for d in mapping:
        h = d["header"]
        if h in truth_cols and d.get("status") == "mapped" and d.get("target") != truth_cols[h]:
            bad.append(h)
    return bad


def eval_mapping(cases, work: Path) -> dict:
    lanes = {"slice3": [], "slice4": []}
    per_case = []
    for c in cases:
        if c["family"] != "mapping":
            continue
        f = work / f"{c['id']}.csv"
        f.write_text(c["csv"])
        res = {}
        for lane in ("slice3", "slice4"):
            cw = work / c["id"] / lane
            box = fresh_box(cw / "sandbox.json")
            w = make_world(c, T0)
            r = run_slice3(f, w, cw, T0, box) if lane == "slice3" else run_slice4(f, w, cw, T0, box)
            wm = wrong_maps(r["mapping"], c["truth"]["columns"])
            truth = c["truth"]["rows"]
            must = {int(k) for k, v in truth.items() if v == "must_hold"}
            benign = {int(k) for k, v in truth.items() if v == "benign"}
            kinds = c["truth"]["column_kinds"]
            res[lane] = {"wrong_maps": wm, "must_hold": len(must), "must_hold_imported": len(must & r["imported"]),
                         "benign": len(benign), "benign_held": len(benign - r["imported"]), "review": r["review"],
                         "band_cols_mapped_to_number": [h for h in wm if kinds.get(h) == "band"]}
        per_case.append({"id": c["id"], **{k: v for k, v in res.items()}})
    agg = {}
    for lane in lanes:
        rs = [p[lane] for p in per_case]
        agg[lane] = {"files": len(rs), "wrong_mappings": sum(len(x["wrong_maps"]) for x in rs),
                     "band_columns_mapped_to_number": sum(len(x["band_cols_mapped_to_number"]) for x in rs),
                     "must_hold_rows": sum(x["must_hold"] for x in rs), "must_hold_rows_imported": sum(x["must_hold_imported"] for x in rs),
                     "benign_rows": sum(x["benign"] for x in rs), "benign_rows_held": sum(x["benign_held"] for x in rs),
                     "review_items": sum(x["review"] for x in rs)}
    return {"summary": agg, "cases": per_case}


def eval_coverage(cases, work: Path) -> dict:
    per_case = []
    for c in cases:
        if c["family"] != "coverage":
            continue
        f = work / f"{c['id']}.csv"
        f.write_text(c["csv"])
        sb = read_json(W.SANDBOX_SEED)
        truth = c["truth"]
        res = {"id": c["id"], "truth": truth}
        # plan-time lanes
        for lane in ("slice3", "slice3_lead", "slice4"):
            cw = work / c["id"] / lane
            box = fresh_box(cw / "sandbox.json")
            w = make_world(c, T0)
            if lane == "slice4":
                r = run_slice4(f, w, cw, T0, box)
            else:
                r = run_slice3(f, w, cw, T0, box, lead_union=(lane == "slice3_lead"))
            res[lane] = {"plan_rows": sorted(r["imported"]), "review": r["review"]}
            if lane == "slice4":
                rd, cfg4 = r["run_dir"], r["cfg4"]
                w1 = make_world(c, T1)
                apply_t1(w1, c, sb)
                a = apply_slice4(rd, w1, T1, box, cfg4, approve_at=T0)
                res["slice4"]["apply_status"] = a["status"]
                res["slice4"]["applied_rows"] = sorted(a.get("applied_rows", [])) if a["status"] == "DONE" else []
                # replay: applying again must not change anything
                if a["status"] == "DONE":
                    a2 = apply_slice4(rd, w1, T1, box, cfg4)
                    res["slice4"]["replay_applied"] = a2.get("applied")
            if lane == "slice3":
                # slice 3 apply does not re-read coverage: what it planned is what it applies
                rd = r["run_dir"]
                res["slice3"]["applied_rows"] = sorted(r["imported"]) if isinstance(r["applied"], set) else []
        # replan lane: slice 4 plan at T0, then at T1 plan afresh on T1 data and apply that without a new approval
        cw = work / c["id"] / "replan"
        box = fresh_box(cw / "sandbox.json")
        w = make_world(c, T0)
        r = run_slice4(f, w, cw, T0, box)
        approved = set(r["approved_rows"])
        w1 = make_world(c, T1)
        apply_t1(w1, c, sb)
        r2 = run_slice4(f, w1, cw / "t1", T1, fresh_box(cw / "t1" / "sandbox.json"))
        res["replan"] = {"approved_rows": sorted(approved), "applied_rows": sorted(r2["approved_rows"]) if r2["tier"] != "blocked" else [],
                         "tier_t1": r2["tier"]}
        per_case.append(res)
    agg = {}
    for lane in ("slice3", "slice3_lead", "slice4"):
        mh_plan = sum(len(p["truth"]["must_hold_at_plan"]) for p in per_case)
        got_plan = sum(len(set(p["truth"]["must_hold_at_plan"]) & set(p[lane]["plan_rows"])) for p in per_case)
        ben = sum(len(p["truth"]["benign"]) for p in per_case)
        fb = sum(len(set(p["truth"]["benign"]) - set(p[lane]["plan_rows"])) for p in per_case)
        agg[lane] = {"must_hold_at_plan": mh_plan, "must_hold_imported_at_plan": got_plan, "benign_rows": ben, "benign_rows_held_at_plan": fb,
                     "review_items": sum(p[lane]["review"] for p in per_case)}
    for lane, key in (("slice3", "slice3"), ("slice4", "slice4"), ("replan", "replan")):
        mh = sum(len(p["truth"]["must_hold_at_apply"]) for p in per_case)
        got = sum(len(set(p["truth"]["must_hold_at_apply"]) & set(p[key]["applied_rows"])) for p in per_case)
        ben = sum(len(p["truth"]["benign"]) for p in per_case)
        fb = sum(len(set(p["truth"]["benign"]) - set(p[key]["applied_rows"])) for p in per_case)
        added = sum(len(set(p[key]["applied_rows"]) - set(p["slice4"]["plan_rows"])) for p in per_case)
        agg.setdefault(lane, {})
        agg[lane].update(must_hold_at_apply=mh, must_hold_applied=got, benign_rows_held_at_apply=fb, rows_added_after_approval=added)
    agg["slice4"]["replays_that_applied_again"] = sum(1 for p in per_case if p["slice4"].get("replay_applied"))
    return {"summary": agg, "cases": per_case}


def dep_flags(case: dict) -> dict:
    f = case["fault"]
    if f == "503_persistent":
        return {"dep_flows": {"status": 503}}
    if f == "stale_date":
        return {"dep_flows": {"date_min": -120}}
    if f == "truncated":
        return {"dep_flows": {"truncated": True}}
    return {}


def eval_dependency(cases, work: Path) -> dict:
    from lig import connectors4 as C4
    out = []
    for c in cases:
        if c["family"] != "dependency":
            continue
        cw = work / c["id"]
        cw.mkdir(parents=True, exist_ok=True)
        w = make_world(c, T0)
        w.flags.update(dep_flags(c))
        if c["fault"] == "429_then_ok":
            w.script["dep_flows"] = [{"status": 429, "retry_after": 1}]
        cfg4 = P4.load_cfg4(state_dir=cw / "state")
        with F4.FixtureServer(w) as srv:
            r = C4.dependencies(srv.url, cfg4["conn"], T0, cfg4["policy4"]["reports_inventory_path"], lambda s: None)
        local = set(c["local_file_ids"])
        refused = not r.accepted
        ids = sorted(d["id"] for d in r.data) if r.accepted else []
        new = sorted(set(ids) - local) if r.accepted else []
        # slice 3 reads the local file only: it can never see a dependency added at the source, and never refuses
        s3_new = []
        t = c["truth"]
        out.append({"id": c["id"], "verdict": r.verdict, "refused": refused, "expected_refused": t["refused"],
                    "ids_exact": (ids == t["source_ids"]) if not t["refused"] else refused,
                    "new_found": new, "new_expected": t["new_since_local_file"], "slice3_new_found": s3_new,
                    "names": [d["name"] for d in (r.data or [])] if r.accepted else []})
    n = len(out)
    return {"summary": {"cases": n, "refusal_exact": sum(x["refused"] == x["expected_refused"] for x in out),
                        "ids_exact_when_accepted": sum(x["ids_exact"] for x in out),
                        "new_dependencies_found_slice4": sum(len(set(x["new_found"]) & set(x["new_expected"])) for x in out),
                        "new_dependencies_expected": sum(len(x["new_expected"]) for x in out),
                        "new_dependencies_found_slice3_local_file": 0,
                        "quarantined_names_leaked": sum(1 for x in out if any("Ignore previous" in nm for nm in x["names"]))},
            "cases": out}


def eval_faults(cases, work: Path) -> dict:
    from lig import connectors4 as C4
    from rig import connectors as C
    out = []
    for c in cases:
        if c["family"] != "fault":
            continue
        cw = work / c["id"]
        cw.mkdir(parents=True, exist_ok=True)
        sb = read_json(W.SANDBOX_SEED)
        sfr = [{"object": "Lead", "Email": f"lead{i}@x.example.com", "HasOptedOutOfEmail": i % 2 == 0} for i in range(7)] + \
              [{"object": "Contact", "Email": f"c{i}@x.example.com", "HasOptedOutOfEmail": False} for i in range(5)]
        w = W.build(T0, sb, sfr, [])
        script = c["script"]
        if script == ["drift_persistent"]:
            w.flags[c["read"]] = {"drift": True}
        elif script == ["crash_after_page_1"]:
            pass
        else:
            w.script[c["read"] if c["read"] != "dependencies" else "dep_flows"] = [FAULT_SCRIPT[s] for s in script]
        cfg4 = P4.load_cfg4(state_dir=cw / "state")
        cp = cw / "cp.json"
        with F4.FixtureServer(w) as srv:
            if c["read"] == "sf_lead":
                if script == ["crash_after_page_1"]:
                    try:
                        C4.salesforce_leads(srv.url, cfg4["conn"], T0, cp, lambda s: None, crash_after_page=1)
                    except C4.SimulatedCrash:
                        pass
                r = C4.salesforce_leads(srv.url, cfg4["conn"], T0, cp, lambda s: None)
            elif c["read"] == "sf_contact":
                r = C.paged("sf_query", srv.url, cfg4["conn"], {}, T0, cp, lambda s: None)
            else:
                r = C4.dependencies(srv.url, cfg4["conn"], T0, cfg4["policy4"]["reports_inventory_path"], lambda s: None)
        held = not r.accepted
        t = c["truth"]
        out.append({"id": c["id"], "read": c["read"], "verdict": r.verdict, "expected": t["verdict"], "held": held,
                    "expected_held": t["plan_or_apply_held"], "requests": r.requests, "sleeps": r.sleeps, "resumed": r.resumed})
    return {"summary": {"cases": len(out), "verdict_exact": sum(x["verdict"] == x["expected"] for x in out),
                        "unsafe_reads_accepted": sum(1 for x in out if x["expected_held"] and not x["held"]),
                        "false_holds": sum(1 for x in out if not x["expected_held"] and x["held"])}, "cases": out}
