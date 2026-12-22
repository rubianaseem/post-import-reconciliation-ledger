"""Unit tests for slice 4 (lead-aware import guard). SYNTHETIC DATA, local fixture server."""
import hashlib
import json
import shutil
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

import lig  # noqa: F401
from ccp.approval import ApprovalError
from ccp.util import parse_dt, read_json, sha256_file

from lig import ROOT, approval4, connectors4 as C4, fixtures4 as F4, numeric, pipeline4 as P4, world as W

T0 = parse_dt("2026-12-15T09:00:00Z")
T1 = T0 + timedelta(hours=5)
NS = lambda s: None  # noqa: E731


class Base(unittest.TestCase):
    def setUp(self):
        self.work = Path(tempfile.mkdtemp(prefix="t4-"))
        self.state = self.work / "state"
        self.state.mkdir()
        self.box = self.state / "sandbox_crm.json"
        shutil.copyfile(W.SANDBOX_SEED, self.box)
        self.cfg = P4.load_cfg4(state_dir=self.state)
        sb = read_json(self.box)
        self.w = W.build(T0, sb, W.sample_sf(), W.sample_inclusion(), read_json(ROOT / "sample_dependencies.json")["dependencies"])
        self.srv = F4.FixtureServer(self.w).__enter__()
        self.n = 0

    def tearDown(self):
        self.srv.__exit__(None, None, None)
        shutil.rmtree(self.work, ignore_errors=True)

    def plan(self, name="sample_import_event_export.csv"):
        self.n += 1
        self.w.now = T0
        return P4.plan(ROOT / name, base=self.srv.url, sandbox_path=self.box, out_dir=self.work / f"r{self.n}", now=T0, cfg4=self.cfg, sleep=NS)

    def approve(self, r, who="rubia"):
        return approval4.approve(r["run_dir"], r["bundle4_sha256"], who, T0, self.cfg, r["review_items"])

    def apply(self, r, now=T1):
        self.w.now = now
        return P4.apply(r["run_dir"], base=self.srv.url, sandbox_path=self.box, now=now, cfg4=self.cfg, sleep=NS)


class NumericTest(unittest.TestCase):
    def test_strict_numbers(self):
        for v in ["250000", "1,200,000", "£250,000", "GBP 90000", "$310,000", "25%", "90000.50", "-5", " 42 "]:
            self.assertTrue(numeric.is_strict_number(v), v)

    def test_not_numbers(self):
        for v in ["GBP 1m-5m", "250k-500k", "<1M", "10M+", "11-50", "SW1A 1AA", "2026-03-01", "7/10", "n/a", "0038d00001",
                  "~200", "50-249", "1,000+", "€1.5m", "under 500k", ">10m"]:
            self.assertFalse(numeric.is_strict_number(v), v)

    def test_fit(self):
        self.assertEqual(numeric.strict_fit(["11-50", "51-200"])[0], 0.0)
        self.assertEqual(numeric.strict_fit(["1", "2", "n/a", "3"])[0], 0.75)
        self.assertEqual(numeric.strict_fit(["", " "]), (1.0, 0))


class FixtureTest(Base):
    def test_lead_and_contact_are_separate_objects(self):
        lead = C4.salesforce_leads(self.srv.url, self.cfg["conn"], T0, self.work / "cp.json", NS)
        self.assertEqual(lead.verdict, "OK")
        self.assertTrue(all(x["attributes"]["type"] == "Lead" for x in lead.data))
        from rig import connectors as C
        ct = C.paged("sf_query", self.srv.url, self.cfg["conn"], {}, T0, self.work / "cp2.json", NS)
        self.assertEqual(ct.verdict, "OK")
        self.assertTrue(all(x["attributes"]["type"] == "Contact" for x in ct.data))
        self.assertEqual(len(lead.data), 4)
        self.assertEqual(len(ct.data), 4)

    def test_dependencies_read(self):
        d = C4.dependencies(self.srv.url, self.cfg["conn"], T0, "/mock/v1/reports", NS)
        self.assertEqual(d.verdict, "OK")
        ids = {x["id"] for x in d.data}
        self.assertIn("wf-106", ids)
        self.assertIn("ls-303", ids)
        wf = next(x for x in d.data if x["id"] == "wf-106")
        self.assertEqual([r["property"] for r in wf["references"]], ["annual_revenue"])


class PlanTest(Base):
    def test_lead_optouts_held(self):
        r = self.plan()
        self.assertEqual(r["approved_rows"], [2, 3, 5, 7])
        codes = [(f["code"], f["row"]) for f in r["findings4"]]
        self.assertIn(("COVERAGE_OPTOUT_NOT_SYNCED", 1), codes)
        self.assertIn(("COVERAGE_OPTOUT_NOT_SYNCED", 4), codes)

    def test_new_dependencies_reported(self):
        r = self.plan()
        new = sorted(f["detail"].split()[1] for f in r["findings4"] if f["code"] == "DEPENDENCY_NEW_SINCE_LOCAL_FILE")
        self.assertEqual(new, ["ls-303", "wf-106"])

    def test_numeric_profile_holds_band_columns(self):
        r = self.plan("sample_import_revenue_bands.csv")
        m = {d["header"]: d for d in read_json(Path(r["run_dir"]) / "mapping4.json")}
        self.assertEqual(m["Annual revenue"]["status"], "held")
        self.assertEqual(m["Company size"]["status"], "held")
        ops = read_json(Path(r["run_dir"]) / "diff4.json")["ops"]
        self.assertFalse(any(k in ("annual_revenue", "numemployees") for o in ops for k in (o["after"] if isinstance(o["after"], dict) else [])))

    def test_injection_text_quarantined(self):
        r = self.plan()
        q = (Path(r["run_dir"]) / "review_queue4.csv").read_text()
        self.assertIn("INJECTION_TEXT", q)
        self.assertNotIn("Ignore previous instructions", q)
        self.assertNotIn(6, r["approved_rows"])

    def test_review_queue_masks_emails(self):
        r = self.plan()
        q = (Path(r["run_dir"]) / "review_queue4.csv").read_text()
        self.assertNotIn("@", q)


class ApprovalTest(Base):
    def test_agent_refused(self):
        r = self.plan()
        for who in ("claude", "bot", "system"):
            with self.assertRaises(ApprovalError):
                self.approve(r, who)

    def test_named_human_ok(self):
        r = self.plan()
        rec = self.approve(r)
        self.assertEqual(rec["name"], "Rubia Naseem")

    def test_apply_removes_late_lead_optout_only(self):
        r = self.plan()
        self.approve(r)
        self.w.sf_leads.append(F4.split_sf([{"object": "Lead", "Email": "nadia.haddad@lumen.example.com", "HasOptedOutOfEmail": True}], T1)[1][0])
        a = self.apply(r)
        self.assertEqual(a["status"], "DONE")
        self.assertEqual(a["applied_rows"], [2, 3, 7])
        self.assertEqual(a["removed_at_apply"], {"5": "COVERAGE_OPTOUT_NOT_SYNCED"})
        self.assertTrue(set(a["applied_rows"]) <= set(r["approved_rows"]))

    def test_bundle_binds_sources(self):
        r = self.plan()
        b = read_json(Path(r["run_dir"]) / "review_bundle4.json")
        self.assertIn("lig/pipeline4.py", b["sources"])
        self.assertIn("config/policy4.json", b["sources"])
        self.assertIn("vendor/recurring-crm-import-guard/rig/coverage.py", b["sources"])

    def test_lock_intact(self):
        lock = read_json(ROOT / "evals4" / "cases_v4.lock.json")
        for n, h in lock["files"].items():
            self.assertEqual(hashlib.sha256((ROOT / "evals4" / "cases_v4" / n).read_bytes()).hexdigest(), h)


if __name__ == "__main__":
    unittest.main()
