"""Unit tests for post-import-reconciliation-ledger."""
from __future__ import annotations

import hashlib
import shutil
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

import agent
from pir import ROOT
from pir.audit import verify_chain
from pir.ingest import load_standalone
from pir.reconcile import reconcile
from pir.util import escape_csv_cell, norm_email, parse_dt, read_json, sha256_file


class TestCore(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.policy = read_json(ROOT / "config" / "policy.json")

    def test_norm_email_strips_unicode_space(self) -> None:
        self.assertEqual(norm_email(" \u00a0Alice@Example.COM\u200b "), "alice@example.com")

    def test_parse_dt_mixed_formats(self) -> None:
        a = parse_dt("2026-12-22T10:00:00Z")
        b = parse_dt("2026-12-22 10:00:00+00:00")
        self.assertEqual(a, b)
        self.assertIsNone(parse_dt("not-a-timestamp"))

    def test_escape_csv_cell(self) -> None:
        self.assertEqual(escape_csv_cell("=1+1"), "'=1+1")
        self.assertEqual(escape_csv_cell("Acme Ltd"), "Acme Ltd")

    def test_vendor_all_230_pins(self) -> None:
        lock = ROOT / "vendor" / "VENDOR.sha256"
        base = ROOT / "vendor" / "lead-aware-import-guard"
        lines = [ln.strip() for ln in lock.read_text(encoding="utf-8").splitlines() if ln.strip()]
        self.assertEqual(len(lines), 230)
        for ln in lines:
            h, rel = ln.split("  ", 1)
            self.assertEqual(sha256_file(base / rel), h, rel)

    def test_heldout_lock_matches(self) -> None:
        lock = ROOT / "evals" / "cases_v1_heldout.sha256"
        for ln in lock.read_text(encoding="utf-8").splitlines():
            if not ln.strip():
                continue
            h, rel = ln.split("  ", 1)
            self.assertEqual(hashlib.sha256((ROOT / rel).read_bytes()).hexdigest(), h, rel)

    def test_sample_inputs_reconciles_all_expected_incidents(self) -> None:
        b = load_standalone(ROOT / "sample_inputs", self.policy)
        pkt = reconcile(b, self.policy)
        codes = {i["code"] for i in pkt["incidents"]}
        self.assertIn("OPT_OUT_REGRESSION", codes)
        self.assertIn("LIFECYCLE_STAGE_REGRESSION", codes)
        self.assertIn("BLANK_OVERWROTE_VALUE", codes)
        self.assertIn("DUPLICATE_RECORD_CREATED", codes)
        self.assertIn("REMOVED_ROW_IMPORTED", codes)
        self.assertIn("OUT_OF_BAND_EDIT_CONFLICT", codes)
        self.assertEqual(pkt["replayed_idempotency_keys"], 1)

    def test_cli_plan_show_verify(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "run"
            rc = agent.main(["plan", "--case-dir", str(ROOT / "sample_inputs"), "--out", str(out)])
            self.assertEqual(rc, 0)
            self.assertTrue((out / "packet.json").exists())
            self.assertTrue((out / "packet.md").exists())
            self.assertTrue((out / "review_queue.csv").exists())
            ok, n, _ = verify_chain(out / "audit.jsonl")
            self.assertTrue(ok)
            self.assertEqual(n, 1)

    def test_cli_rejects_agent_approver(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "run"
            agent.main(["plan", "--case-dir", str(ROOT / "sample_inputs"), "--out", str(out)])
            sha = sha256_file(out / "packet.json")
            rc = agent.main(["approve", str(out), "--approver", "claude-agent", "--sha256", sha, "--ack-items", "0"])
            self.assertEqual(rc, 2)

    def test_cli_rejects_missing_case_dir(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            rc = agent.main(["plan", "--case-dir", str(Path(td) / "nope"), "--out", str(Path(td) / "o")])
            self.assertEqual(rc, 2)

    def test_sample_slice4_release_present(self) -> None:
        self.assertTrue((ROOT / "sample_slice4_release" / "review_bundle4.json").exists())
        self.assertTrue((ROOT / "sample_slice4_release" / "approval4.json").exists())
        self.assertTrue((ROOT / "sample_slice4_release" / "apply_result.json").exists())

    def test_no_auto_approve_flag(self) -> None:
        src = (ROOT / "agent.py").read_text(encoding="utf-8")
        self.assertNotIn("--auto-approve", src)

    def test_secondary_email_benign_no_incident(self) -> None:
        b = load_standalone(ROOT / "evals" / "cases_v1" / "heldout" / "H11_secondary_email_no_change", self.policy)
        pkt = reconcile(b, self.policy)
        self.assertEqual(pkt["incidents"], [])

    def test_duplicate_plus_drop_caught(self) -> None:
        b = load_standalone(ROOT / "evals" / "cases_v1" / "heldout" / "H03_duplicate_and_drop_cancel", self.policy)
        pkt = reconcile(b, self.policy)
        self.assertEqual(sorted(i["code"] for i in pkt["incidents"]), ["APPROVED_ROW_NOT_IMPORTED", "DUPLICATE_RECORD_CREATED"])

    def test_13d_vs_15d_restore_boundary(self) -> None:
        b13 = load_standalone(ROOT / "evals" / "cases_v1" / "heldout" / "H13_restore_window_13_days_ok", self.policy)
        b15 = load_standalone(ROOT / "evals" / "cases_v1" / "heldout" / "H14_restore_window_15_days_expired", self.policy)
        p13 = reconcile(b13, self.policy)
        p15 = reconcile(b15, self.policy)
        self.assertEqual([p["action"] for p in p13["proposals"]], ["restore_field_value"])
        self.assertEqual([p["action"] for p in p15["proposals"]], ["export_reimport_remediation"])

    def test_out_of_order_history_sorted(self) -> None:
        b = load_standalone(ROOT / "evals" / "cases_v1" / "adversarial" / "A09_out_of_order_history", self.policy)
        pkt = reconcile(b, self.policy)
        self.assertEqual([p["action"] for p in pkt["proposals"]], ["hold_for_manual_merge"])


if __name__ == "__main__":
    unittest.main()
