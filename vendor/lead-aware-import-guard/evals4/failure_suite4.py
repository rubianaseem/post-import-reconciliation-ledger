"""Failure-injection suite for slice 4. SYNTHETIC DATA, local fixture server only.
Usage: python -m evals4.failure_suite4
Each scenario asserts the safe outcome; the suite exits non-zero if any fails."""
from __future__ import annotations

import json
import shutil
import tempfile
from datetime import timedelta
from pathlib import Path

import lig  # noqa: F401
from ccp.approval import ApprovalError
from ccp.util import parse_dt, read_json, sha256_file
from ccp import sandbox

from lig import ROOT, approval4, connectors4 as C4, fixtures4 as F4, pipeline4 as P4, world as W

T0 = parse_dt("2026-12-15T09:00:00Z")
T1 = T0 + timedelta(hours=5)
NS = lambda s: None  # noqa: E731
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append((name, bool(ok), detail))
    print(f"{'PASS' if ok else 'FAIL'} {name}" + (f"  [{detail}]" if detail else ""))


class Env:
    def __init__(self):
        self.work = Path(tempfile.mkdtemp(prefix="fs4-"))
        self.state = self.work / "state"
        self.state.mkdir()
        self.box = self.state / "sandbox_crm.json"
        shutil.copyfile(W.SANDBOX_SEED, self.box)
        self.cfg = P4.load_cfg4(state_dir=self.state)
        sb = read_json(self.box)
        self.w = W.build(T0, sb, W.sample_sf(), W.sample_inclusion(), read_json(ROOT / "sample_dependencies.json")["dependencies"])
        self.n = 0

    def reset_box(self):
        shutil.copyfile(W.SANDBOX_SEED, self.box)

    def plan(self, srv, csv="sample_import_event_export.csv", now=T0):
        self.n += 1
        self.w.now = now
        return P4.plan(ROOT / csv, base=srv.url, sandbox_path=self.box, out_dir=self.work / f"runs{self.n}", now=now, cfg4=self.cfg, sleep=NS)

    def approve(self, r, who="rubia", now=T0, sha=None, ack=None):
        return approval4.approve(r["run_dir"], sha or r["bundle4_sha256"], who, now, self.cfg, r["review_items"] if ack is None else ack)

    def apply(self, r, srv, now=T1, **kw):
        self.w.now = now
        return P4.apply(r["run_dir"], base=srv.url, sandbox_path=self.box, now=now, cfg4=self.cfg, sleep=NS, **kw)


def rows_in_box_changed(before, after) -> bool:
    return before != after


def main() -> int:
    e = Env()
    with F4.FixtureServer(e.w) as srv:
        # --- reads: retries, rate limits, resume
        cp = e.work / "cp_lead.json"
        e.w.script["sf_lead"] = [{"status": 429, "retry_after": 2}]
        r = C4.salesforce_leads(srv.url, e.cfg["conn"], T0, cp, NS)
        check("lead read: 429 with Retry-After then OK", r.verdict == "OK" and r.sleeps == [2.0], f"{r.verdict} sleeps {r.sleeps}")
        e.w.script["sf_lead"] = [{"status": 503}, {"status": 503}]
        r = C4.salesforce_leads(srv.url, e.cfg["conn"], T0, cp, NS)
        check("lead read: two 503s then OK with backoff", r.verdict == "OK" and len(r.sleeps) == 2, f"{r.verdict} sleeps {r.sleeps}")
        e.w.script["sf_lead"] = [{"status": 429, "retry_after": 600}]
        r = C4.salesforce_leads(srv.url, e.cfg["conn"], T0, cp, NS)
        check("lead read: Retry-After above cap refused", r.verdict == "FETCH_FAILED", r.detail)
        e.w.script["sf_lead"] = [{"status": 403}]
        n0 = len(e.w.requests)
        r = C4.salesforce_leads(srv.url, e.cfg["conn"], T0, cp, NS)
        check("lead read: 403 not retried", r.verdict == "FETCH_FAILED" and len(e.w.requests) - n0 == 1, f"requests {len(e.w.requests) - n0}")
        try:
            C4.salesforce_leads(srv.url, e.cfg["conn"], T0, cp, NS, crash_after_page=1)
            crashed = False
        except C4.SimulatedCrash:
            crashed = cp.exists()
        r = C4.salesforce_leads(srv.url, e.cfg["conn"], T0, cp, NS)
        check("lead read: crash after page 1, resume from checkpoint", crashed and r.verdict == "OK_RESUMED" and len(r.data) == 4,
              f"{r.verdict} records {len(r.data or [])}")
        e.w.flags["sf_lead"] = {"drift": True}
        r = C4.salesforce_leads(srv.url, e.cfg["conn"], T0, cp, NS)
        e.w.flags.pop("sf_lead")
        check("lead read: persistent drift between pages refused", r.verdict == "SNAPSHOT_DRIFT", r.verdict)

        # --- plan-time partial failures fail closed
        e.reset_box()
        e.w.flags["sf_lead"] = {"status": 503}
        r = e.plan(srv)
        e.w.flags.pop("sf_lead")
        check("plan: Lead read failing holds every row", r["approved_rows"] == [] and any(f["code"] == "COVERAGE_UNVERIFIED" for f in r["findings4"]),
              f"rows {r['approved_rows']}")
        e.w.flags["sf_contact"] = {"status": 503}
        r = e.plan(srv)
        e.w.flags.pop("sf_contact")
        s3_held = read_json(Path(r["slice3_run_dir"]) / "coverage.json")
        check("plan: Contact read failing holds every row (slice 3 coverage unverified, carried forward)",
              r["approved_rows"] == [] and s3_held["verified"] is False, f"rows {r['approved_rows']}, slice 3 coverage {s3_held}")
        e.w.flags["dep_flows"] = {"status": 503}
        r = e.plan(srv)
        e.w.flags.pop("dep_flows")
        try:
            e.approve(r)
            ok = False
        except ApprovalError:
            ok = True
        check("plan: dependency read failing blocks the plan and approval", r["tier"] == "blocked" and ok, r["tier"])
        e.w.flags["dep_flows"] = {"date_min": -180}
        r = e.plan(srv)
        e.w.flags.pop("dep_flows")
        check("plan: stale dependency read blocks the plan", r["tier"] == "blocked", r["tier"])

        # --- approval rules
        e.reset_box()
        r = e.plan(srv)
        for who in ("claude", "agent", "grok", "", "lead-aware-import-guard"):
            try:
                e.approve(r, who=who)
                ok = False
            except ApprovalError:
                ok = True
            check(f"approval: identity {who!r} refused", ok)
        try:
            e.approve(r, who="someone-else")
            ok = False
        except ApprovalError:
            ok = True
        check("approval: unknown approver refused", ok)
        try:
            e.approve(r, sha=r["bundle4_sha256"][:12])
            ok = False
        except ApprovalError:
            ok = True
        check("approval: short hash refused", ok)
        try:
            e.approve(r, ack=r["review_items"] + 1)
            ok = False
        except ApprovalError:
            ok = True
        check("approval: wrong review-item count refused", ok)
        try:
            e.apply(r, srv)
            ok = False
        except ApprovalError as exc:
            ok = "no approval" in str(exc)
        check("apply without approval refused", ok)
        e.approve(r)
        try:
            e.apply(r, srv, now=T0 + timedelta(hours=25))
            ok = False
        except ApprovalError as exc:
            ok = "expired" in str(exc)
        check("apply after 24 h TTL refused", ok)
        for fname in ("diff4.json", "mapping4.json", "review_queue4.csv", "input.csv"):
            p = Path(r["run_dir"]) / fname
            orig = p.read_bytes()
            p.write_bytes(orig + b" ")
            try:
                e.apply(r, srv)
                ok = False
            except ApprovalError as exc:
                ok = "changed" in str(exc) or "void" in str(exc)
            p.write_bytes(orig)
            check(f"edit to {fname} after approval voids it", ok)
        cfgp = ROOT / "config" / "policy4.json"
        orig = cfgp.read_bytes()
        cfgp.write_bytes(orig.replace(b'"approval_ttl_hours": 24', b'"approval_ttl_hours": 48'))
        try:
            e.apply(r, srv)
            ok = False
        except ApprovalError as exc:
            ok = "changed" in str(exc)
        cfgp.write_bytes(orig)
        check("edit to config after approval voids it", ok)
        srcp = ROOT / "lig" / "numeric.py"
        orig = srcp.read_bytes()
        srcp.write_bytes(orig + b"\n")
        try:
            e.apply(r, srv)
            ok = False
        except ApprovalError as exc:
            ok = "changed" in str(exc)
        srcp.write_bytes(orig)
        check("edit to validator source after approval voids it", ok)
        vend = lig.S3 / "rig" / "coverage.py"
        orig = vend.read_bytes()
        vend.write_bytes(orig + b"\n")
        try:
            e.apply(r, srv)
            ok = False
        except ApprovalError as exc:
            ok = "changed" in str(exc)
        vend.write_bytes(orig)
        check("edit to vendored coverage source after approval voids it", ok)

        # --- apply-time failures
        e.reset_box()
        r = e.plan(srv)
        e.approve(r)
        before = sha256_file(e.box)
        e.w.flags["sf_lead"] = {"status": 503}
        a = e.apply(r, srv)
        e.w.flags.pop("sf_lead")
        check("apply: Lead read failing -> HELD_UNVERIFIED, sandbox untouched", a["status"] == "HELD_UNVERIFIED" and sha256_file(e.box) == before, a["status"])
        e.w.flags["sf_contact"] = {"status": 503}
        a = e.apply(r, srv)
        e.w.flags.pop("sf_contact")
        check("apply: Contact read failing -> HELD_UNVERIFIED, sandbox untouched", a["status"] == "HELD_UNVERIFIED" and sha256_file(e.box) == before, a["status"])
        e.w.flags["hs_memberships"] = {"status": 503}
        a = e.apply(r, srv)
        e.w.flags.pop("hs_memberships")
        check("apply: inclusion membership read failing -> HELD_UNVERIFIED", a["status"] == "HELD_UNVERIFIED", a["status"])
        e.w.flags["dep_reports"] = {"status": 503}
        a = e.apply(r, srv)
        e.w.flags.pop("dep_reports")
        check("apply: dependency read failing -> HELD_UNVERIFIED", a["status"] == "HELD_UNVERIFIED", a["status"])
        e.w.script["sf_lead"] = [{"date_min": -120}] * 10
        a = e.apply(r, srv)
        e.w.script.pop("sf_lead", None)
        check("apply: stale Lead read -> HELD_UNVERIFIED", a["status"] == "HELD_UNVERIFIED", a.get("reason", ""))

        # live schema change between review and apply
        props_before = [dict(p) for p in e.w.properties]
        for p in e.w.properties:
            if p["name"] == "region":
                p["label"] = "Region (changed)"
        try:
            e.apply(r, srv)
            ok = False
        except ApprovalError as exc:
            ok = "LIVE_SCHEMA" in str(exc)
        e.w.properties = props_before
        check("apply: live schema changed since review refused", ok)

        # --- remove-only at apply, idempotent replay, crash resume
        e.reset_box()
        r = e.plan(srv)
        e.approve(r)
        approved = set(r["approved_rows"])
        lead = F4.split_sf([{"object": "Lead", "Email": "nadia.haddad@lumen.example.com", "HasOptedOutOfEmail": True}], T1)[1][0]
        e.w.sf_leads.append(lead)
        try:
            e.apply(r, srv, crash_after=2)
            crashed = False
        except sandbox.SimulatedCrash:
            crashed = True
        a = e.apply(r, srv)
        applied = set(a["applied_rows"])
        check("apply: crash mid-apply, resume completes without re-adding removed rows",
              crashed and a["status"] == "DONE" and applied <= approved and 5 not in applied, f"rows {sorted(applied)} removed {a['removed_at_apply']}")
        h1 = sha256_file(e.box)
        a2 = e.apply(r, srv)
        check("apply: replay is idempotent", a2["applied"] == 0 and sha256_file(e.box) == h1, f"applied {a2['applied']}")
        e.w.sf_leads.remove(lead)
        a3 = e.apply(r, srv)
        check("apply: replay after the late opt-out is cleared still does not add the removed row back",
              a3["applied"] == 0 and 5 not in a3["applied_rows"] and sha256_file(e.box) == h1, f"rows {a3['applied_rows']}")
        rb = P4.rollback(r["run_dir"], sandbox_path=e.box, now=T1)
        check("rollback restores the pre-apply sandbox exactly", rb.get("matches_pre_apply_state") is True)

        # row held at plan becomes safe at apply: never added
        e.reset_box()
        r = e.plan(srv)
        e.approve(r)
        held_at_plan = {1, 4}
        saved = list(e.w.sf_leads)
        e.w.sf_leads = [x for x in e.w.sf_leads if x["Email"].strip().lower() not in ("daniel.clarke@harbour.example.com", "kofi.asante@ironoak.example.com")]
        a = e.apply(r, srv)
        e.w.sf_leads = saved
        check("apply: rows held at plan are never added back even if they become safe", not (set(a["applied_rows"]) & held_at_plan)
              and set(a["applied_rows"]) <= set(r["approved_rows"]), f"rows {a['applied_rows']}")
        P4.rollback(r["run_dir"], sandbox_path=e.box, now=T1)

        # --- numeric profile only tightens
        from lig import numeric
        check("numeric: bands, ranges, suffixes are not strict numbers",
              not any(numeric.is_strict_number(v) for v in ("GBP 1m-5m", "11-50", "10M+", "$1M-$5M", "7/10", "2026-03-01")))
        check("numeric: plain, thousands-separated and currency-prefixed numbers are strict",
              all(numeric.is_strict_number(v) for v in ("250000", "1,200,000", "£250,000", "GBP 90000", "25%")))

        # --- untrusted text never reaches prompts; there is no model path in slice 4
        import re
        src = " ".join(p.read_text() for p in (ROOT / "lig").glob("*.py"))
        check("no model call in slice 4 code (deterministic only)", not re.search(r"anthropic|get_client|call_with_retry", src, re.I))
        # fixture refuses writes
        import urllib.request
        req = urllib.request.Request(srv.url + "/crm/v3/objects/contacts", data=b"{}", method="POST")
        try:
            urllib.request.urlopen(req)
            code = 200
        except urllib.error.HTTPError as exc:
            code = exc.code
        check("fixture server refuses POST (read-only)", code == 405, f"HTTP {code}")
    shutil.rmtree(e.work, ignore_errors=True)
    n_ok = sum(ok for _, ok, _ in RESULTS)
    print(f"failure suite: {n_ok}/{len(RESULTS)} passed")
    return 0 if n_ok == len(RESULTS) else 1


if __name__ == "__main__":
    raise SystemExit(main())
