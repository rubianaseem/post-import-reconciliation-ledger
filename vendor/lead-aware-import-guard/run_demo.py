"""End-to-end demo of the lead-aware import guard. SYNTHETIC DATA, local fixture server, sandbox file only, no API key."""
from __future__ import annotations

import json
import shutil
from datetime import timedelta
from pathlib import Path

import lig  # noqa: F401
from ccp.approval import ApprovalError
from ccp.util import parse_dt, read_json, sha256_file
from rig import pipeline3 as P3

from lig import ROOT, approval4, fixtures4 as F4, pipeline4 as P4, world as W

NOW = parse_dt("2026-12-15T09:00:00Z")
APPLY = NOW + timedelta(hours=5)


def slice3_rows(r4: dict) -> list[int]:
    return sorted({o["row"] for o in read_json(Path(r4["slice3_run_dir"]) / "diff3.json")["ops"]})


def approve(rd, now, cfg4):
    b = read_json(Path(rd) / "review_bundle4.json")
    return approval4.approve(rd, sha256_file(Path(rd) / "review_bundle4.json"), "rubia", now, cfg4, b["review_items"])


def main() -> int:
    work = ROOT / "outputs" / "demo"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    state = work / "state"
    state.mkdir()
    box = state / "sandbox_crm.json"
    shutil.copyfile(W.SANDBOX_SEED, box)
    cfg4 = P4.load_cfg4(state_dir=state)
    sb = read_json(box)
    deps = read_json(ROOT / "sample_dependencies.json")["dependencies"]
    w = W.build(NOW, sb, W.sample_sf(), W.sample_inclusion(), deps)
    ns = lambda s: None  # noqa: E731
    print("SYNTHETIC DEMO. Local fixture server on 127.0.0.1, sandbox file only, no API key (deterministic checks, not AI).")
    with F4.FixtureServer(w) as srv:
        # 1. Lead-aware coverage at plan time
        w.now = NOW
        r1 = P4.plan(ROOT / "sample_import_event_export.csv", base=srv.url, sandbox_path=box, out_dir=work / "runs", now=NOW,
                     cfg4=cfg4, sleep=ns)
        ev = read_json(Path(r1["run_dir"]) / "connector_evidence4.json")
        print("1. reads:", ", ".join(f"{k} {v['verdict']}" for k, v in sorted(ev.items())))
        print(f"   event export: slice 3 as shipped plans rows {slice3_rows(r1)}; slice 4 plans rows {r1['approved_rows']} (tier {r1['tier']})")
        for f in r1["findings4"]:
            if f["severity"] in ("high", "medium"):
                print(f"   {f['code']}{' row ' + str(f['row']) if f['row'] else ''}: {f['detail'][:100]}")
        rd1 = Path(r1["run_dir"])
        try:
            approval4.approve(rd1, r1["bundle4_sha256"], "claude", NOW, cfg4, r1["review_items"])
        except ApprovalError as exc:
            print(f"   approve as 'claude' -> refused: {exc}")
        approve(rd1, NOW, cfg4)
        # between approval and apply, a Lead opts out
        w.sf_leads.append(F4.split_sf([{"object": "Lead", "Email": "nadia.haddad@lumen.example.com", "HasOptedOutOfEmail": True}], APPLY)[1][0])
        w.now = APPLY
        a1 = P4.apply(rd1, base=srv.url, sandbox_path=box, now=APPLY, cfg4=cfg4, sleep=ns)
        print(f"2. approved as rubia; at apply a Salesforce Lead opted out -> apply {a1['status']}: rows applied {a1['applied_rows']}, "
              f"removed at apply {a1['removed_at_apply']}")
        a1b = P4.apply(rd1, base=srv.url, sandbox_path=box, now=APPLY, cfg4=cfg4, sleep=ns)
        print(f"   replay of the same apply: applied {a1b['applied']} ops (idempotent)")
        rb = P4.rollback(rd1, sandbox_path=box, now=APPLY)
        print(f"   rollback restores the sandbox exactly: {rb.get('matches_pre_apply_state')}")

        # 3. Lead read fails at apply -> fail closed
        w.sf_leads = [x for x in w.sf_leads if "nadia" not in x["Email"].lower()]
        w.now = NOW
        r2 = P4.plan(ROOT / "sample_import_event_export.csv", base=srv.url, sandbox_path=box, out_dir=work / "runs2", now=NOW,
                     cfg4=cfg4, sleep=ns)
        approve(r2["run_dir"], NOW, cfg4)
        w.flags["sf_lead"] = {"status": 503}
        w.now = APPLY
        a2 = P4.apply(r2["run_dir"], base=srv.url, sandbox_path=box, now=APPLY, cfg4=cfg4, sleep=ns)
        w.flags.pop("sf_lead")
        print(f"3. apply with the Lead read failing ({a2.get('reason')}) -> {a2['status']}, applied {a2['applied']} ops")

        # 4. stricter numeric profile
        w.now = NOW
        r3 = P4.plan(ROOT / "sample_import_revenue_bands.csv", base=srv.url, sandbox_path=box, out_dir=work / "runs3", now=NOW,
                     cfg4=cfg4, sleep=ns)
        rd3 = Path(r3["run_dir"])
        m3 = read_json(Path(r3["slice3_run_dir"]) / "manifest3.json")
        s2map = read_json(Path(m3["slice2_run_dir"]) / "mapping.json")
        m4 = read_json(rd3 / "mapping4.json")
        show = lambda m: ", ".join(f"'{d['header']}' -> {d['target']} ({d['status']})" for d in m if d["header"] in ("Annual revenue", "Company size"))  # noqa: E731
        s3rows = sorted({o["row"] for o in read_json(Path(r3["slice3_run_dir"]) / "diff3.json")["ops"]})
        print(f"4. revenue bands: slice 3 mapping {show(s2map)}; slice 3 plans rows {s3rows}")
        print(f"   slice 4 mapping {show(m4)}; slice 4 plans rows {r3['approved_rows']}")
        for f in r3["findings4"]:
            if f["code"] == "NUMERIC_PROFILE_NOT_STRICT":
                print(f"   {f['code']}: {f['detail'][:110]}")

        # 5. dependency read fails -> plan held
        w.flags["dep_flows"] = {"status": 503}
        r4 = P4.plan(ROOT / "sample_import_event_export.csv", base=srv.url, sandbox_path=box, out_dir=work / "runs4", now=NOW,
                     cfg4=cfg4, sleep=ns)
        w.flags.pop("dep_flows")
        try:
            approve(r4["run_dir"], NOW, cfg4)
            msg = "approved"
        except ApprovalError as exc:
            msg = f"approve refused: {exc}"
        print(f"5. dependency read failing -> tier {r4['tier']}; {msg}")

        # 6. tamper after approval
        w.now = NOW
        r5 = P4.plan(ROOT / "sample_import_event_export.csv", base=srv.url, sandbox_path=box, out_dir=work / "runs5", now=NOW,
                     cfg4=cfg4, sleep=ns)
        approve(r5["run_dir"], NOW, cfg4)
        p = Path(r5["run_dir"]) / "diff4.json"
        d = read_json(p)
        d["ops"] = d["ops"][:-1]
        p.write_text(json.dumps(d))
        try:
            P4.apply(r5["run_dir"], base=srv.url, sandbox_path=box, now=NOW, cfg4=cfg4, sleep=ns)
            print("6. edited diff4.json after approval -> applied (BAD)")
        except ApprovalError as exc:
            print(f"6. edited diff4.json after approval -> refused: {exc}")
    print(f"run folders: {work}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
