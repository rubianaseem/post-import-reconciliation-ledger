"""Deterministic failure-injection and security boundary suite (no network, no API key)."""
from __future__ import annotations

import json
import shutil
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from pir import ROOT
from pir.approval import ApprovalError
from pir.ingest import load_slice4_release
from pir.pipeline import record_decision, run_approve, run_plan, run_release, run_verify_trace
from pir.reconcile import reconcile
from pir.util import escape_csv_cell, read_json, safe_resolve_within, sha256_file, write_json

POLICY = read_json(ROOT / "config" / "policy.json")
APPROVERS = ROOT / "config" / "approvers.json"
NOW = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)


def _copy_case(name: str, dst: Path) -> Path:
    src = ROOT / "evals" / "cases_v1" / "dev" / name
    shutil.copytree(src, dst)
    return dst


def _decide_all(run_dir: Path, by: str = "rubia", decision: str = "approve") -> int:
    pkt = read_json(run_dir / "packet.json")
    for it in pkt["review_items"]:
        record_decision(run_dir, item_id=it["item_id"], decision=decision, decided_by=by, approvers_path=APPROVERS, now=NOW)
    return len(pkt["review_items"])


def _expect_approval_err(fn, label: str) -> None:
    try:
        fn()
    except ApprovalError:
        return
    raise AssertionError(f"{label}: expected ApprovalError")


def run_all() -> tuple[int, int, list[str]]:
    checks: list[tuple[str, object]] = []

    def t(name: str, fn):
        checks.append((name, fn))

    def c_clean_e2e():
        with tempfile.TemporaryDirectory() as td:
            c = _copy_case("D01_clean_create_and_update", Path(td) / "case")
            out = Path(td) / "run"
            r = run_plan(out_dir=out, policy=POLICY, case_dir=c, now=NOW)
            n = _decide_all(out)
            run_approve(out, approver_id="rubia", packet_sha256=r["packet_sha256"], ack_items=n, approvers_path=APPROVERS, policy=POLICY, now=NOW)
            rel = run_release(out, now=NOW)
            assert rel["approved_count"] == 0
            ok, cnt, _ = run_verify_trace(out)
            assert ok and cnt == 3

    def c_refuse_agent_claude():
        with tempfile.TemporaryDirectory() as td:
            c = _copy_case("D09_opt_out_regression", Path(td) / "case")
            out = Path(td) / "run"
            r = run_plan(out_dir=out, policy=POLICY, case_dir=c, now=NOW)
            n = _decide_all(out)
            _expect_approval_err(lambda: run_approve(out, approver_id="claude-agent", packet_sha256=r["packet_sha256"], ack_items=n, approvers_path=APPROVERS, policy=POLICY, now=NOW), "claude-agent")

    def c_refuse_agent_bot():
        with tempfile.TemporaryDirectory() as td:
            c = _copy_case("D09_opt_out_regression", Path(td) / "case")
            out = Path(td) / "run"
            r = run_plan(out_dir=out, policy=POLICY, case_dir=c, now=NOW)
            n = _decide_all(out)
            for aid in ("gpt-5", "grok-bot", "automation-svc", "system", "unknown-human"):
                _expect_approval_err(lambda a=aid: run_approve(out, approver_id=a, packet_sha256=r["packet_sha256"], ack_items=n, approvers_path=APPROVERS, policy=POLICY, now=NOW), aid)

    def c_refuse_agent_decision():
        with tempfile.TemporaryDirectory() as td:
            c = _copy_case("D09_opt_out_regression", Path(td) / "case")
            out = Path(td) / "run"
            run_plan(out_dir=out, policy=POLICY, case_dir=c, now=NOW)
            _expect_approval_err(lambda: record_decision(out, item_id="PROP-001", decision="approve", decided_by="ai-bot", approvers_path=APPROVERS, now=NOW), "ai-bot decide")

    def c_refuse_short_hash():
        with tempfile.TemporaryDirectory() as td:
            c = _copy_case("D09_opt_out_regression", Path(td) / "case")
            out = Path(td) / "run"
            r = run_plan(out_dir=out, policy=POLICY, case_dir=c, now=NOW)
            n = _decide_all(out)
            _expect_approval_err(lambda: run_approve(out, approver_id="rubia", packet_sha256=r["packet_sha256"][:16], ack_items=n, approvers_path=APPROVERS, policy=POLICY, now=NOW), "short hash")

    def c_refuse_wrong_hash():
        with tempfile.TemporaryDirectory() as td:
            c = _copy_case("D09_opt_out_regression", Path(td) / "case")
            out = Path(td) / "run"
            run_plan(out_dir=out, policy=POLICY, case_dir=c, now=NOW)
            n = _decide_all(out)
            _expect_approval_err(lambda: run_approve(out, approver_id="rubia", packet_sha256="a" * 64, ack_items=n, approvers_path=APPROVERS, policy=POLICY, now=NOW), "wrong hash")

    def c_refuse_wrong_ack():
        with tempfile.TemporaryDirectory() as td:
            c = _copy_case("D09_opt_out_regression", Path(td) / "case")
            out = Path(td) / "run"
            r = run_plan(out_dir=out, policy=POLICY, case_dir=c, now=NOW)
            n = _decide_all(out)
            _expect_approval_err(lambda: run_approve(out, approver_id="rubia", packet_sha256=r["packet_sha256"], ack_items=n + 1, approvers_path=APPROVERS, policy=POLICY, now=NOW), "wrong ack")

    def c_refuse_undecided():
        with tempfile.TemporaryDirectory() as td:
            c = _copy_case("D09_opt_out_regression", Path(td) / "case")
            out = Path(td) / "run"
            r = run_plan(out_dir=out, policy=POLICY, case_dir=c, now=NOW)
            _expect_approval_err(lambda: run_approve(out, approver_id="rubia", packet_sha256=r["packet_sha256"], ack_items=1, approvers_path=APPROVERS, policy=POLICY, now=NOW), "undecided")

    def c_refuse_low_tier_approver():
        with tempfile.TemporaryDirectory() as td:
            c = _copy_case("D09_opt_out_regression", Path(td) / "case")
            out = Path(td) / "run"
            r = run_plan(out_dir=out, policy=POLICY, case_dir=c, now=NOW)
            n = _decide_all(out, by="revops-analyst")
            _expect_approval_err(lambda: run_approve(out, approver_id="revops-analyst", packet_sha256=r["packet_sha256"], ack_items=n, approvers_path=APPROVERS, policy=POLICY, now=NOW), "tier")

    def c_refuse_stale_export():
        with tempfile.TemporaryDirectory() as td:
            c = _copy_case("D20_stale_export_blocked", Path(td) / "case")
            out = Path(td) / "run"
            r = run_plan(out_dir=out, policy=POLICY, case_dir=c, now=NOW)
            n = _decide_all(out)
            _expect_approval_err(lambda: run_approve(out, approver_id="rubia", packet_sha256=r["packet_sha256"], ack_items=n, approvers_path=APPROVERS, policy=POLICY, now=NOW), "stale export")

    def c_refuse_plan_hash_mismatch():
        with tempfile.TemporaryDirectory() as td:
            c = _copy_case("D19_plan_hash_mismatch", Path(td) / "case")
            out = Path(td) / "run"
            r = run_plan(out_dir=out, policy=POLICY, case_dir=c, now=NOW)
            n = _decide_all(out)
            _expect_approval_err(lambda: run_approve(out, approver_id="rubia", packet_sha256=r["packet_sha256"], ack_items=n, approvers_path=APPROVERS, policy=POLICY, now=NOW), "plan hash")

    def c_void_on_packet_edit():
        with tempfile.TemporaryDirectory() as td:
            c = _copy_case("D09_opt_out_regression", Path(td) / "case")
            out = Path(td) / "run"
            r = run_plan(out_dir=out, policy=POLICY, case_dir=c, now=NOW)
            n = _decide_all(out)
            run_approve(out, approver_id="rubia", packet_sha256=r["packet_sha256"], ack_items=n, approvers_path=APPROVERS, policy=POLICY, now=NOW)
            pkt = read_json(out / "packet.json")
            pkt["approved_by"] = "tampered"
            write_json(out / "packet.json", pkt)
            _expect_approval_err(lambda: run_release(out, now=NOW), "edited packet")

    def c_void_on_decisions_edit():
        with tempfile.TemporaryDirectory() as td:
            c = _copy_case("D09_opt_out_regression", Path(td) / "case")
            out = Path(td) / "run"
            r = run_plan(out_dir=out, policy=POLICY, case_dir=c, now=NOW)
            n = _decide_all(out)
            run_approve(out, approver_id="rubia", packet_sha256=r["packet_sha256"], ack_items=n, approvers_path=APPROVERS, policy=POLICY, now=NOW)
            dec = read_json(out / "decisions.json")
            dec["PROP-001"]["decision"] = "reject"
            write_json(out / "decisions.json", dec)
            _expect_approval_err(lambda: run_release(out, now=NOW), "edited decisions")

    def c_void_on_input_edit_before_approve():
        with tempfile.TemporaryDirectory() as td:
            c = _copy_case("D09_opt_out_regression", Path(td) / "case")
            out = Path(td) / "run"
            r = run_plan(out_dir=out, policy=POLICY, case_dir=c, now=NOW)
            n = _decide_all(out)
            (c / "post_import_crm.csv").write_text((c / "post_import_crm.csv").read_text() + "\n", encoding="utf-8")
            _expect_approval_err(lambda: run_approve(out, approver_id="rubia", packet_sha256=r["packet_sha256"], ack_items=n, approvers_path=APPROVERS, policy=POLICY, now=NOW), "input modified")

    def c_refuse_expired_approval():
        with tempfile.TemporaryDirectory() as td:
            c = _copy_case("D09_opt_out_regression", Path(td) / "case")
            out = Path(td) / "run"
            r = run_plan(out_dir=out, policy=POLICY, case_dir=c, now=NOW)
            n = _decide_all(out)
            run_approve(out, approver_id="rubia", packet_sha256=r["packet_sha256"], ack_items=n, approvers_path=APPROVERS, policy=POLICY, now=NOW)
            _expect_approval_err(lambda: run_release(out, now=NOW + timedelta(hours=25)), "expired")

    def c_refuse_release_without_approval():
        with tempfile.TemporaryDirectory() as td:
            c = _copy_case("D09_opt_out_regression", Path(td) / "case")
            out = Path(td) / "run"
            run_plan(out_dir=out, policy=POLICY, case_dir=c, now=NOW)
            _expect_approval_err(lambda: run_release(out, now=NOW), "no approval")

    def c_tampered_audit_chain():
        with tempfile.TemporaryDirectory() as td:
            c = _copy_case("D01_clean_create_and_update", Path(td) / "case")
            out = Path(td) / "run"
            run_plan(out_dir=out, policy=POLICY, case_dir=c, now=NOW)
            ap = out / "audit.jsonl"
            ap.write_text(ap.read_text().replace("D01_clean_create_and_update", "TAMPERED"), encoding="utf-8")
            ok, _, _ = run_verify_trace(out)
            assert not ok

    def c_csv_formula_escaping():
        for payload in ("=CMD|' /C calc'!A0", "+1+1", "-2+3", "@SUM(1,2)"):
            esc = escape_csv_cell(payload)
            assert esc.startswith("'"), f"not escaped: {payload} -> {esc}"
        with tempfile.TemporaryDirectory() as td:
            src = ROOT / "evals" / "cases_v1" / "adversarial" / "A06_csv_formula_payload"
            out = Path(td) / "run"
            r = run_plan(out_dir=out, policy=POLICY, case_dir=src, now=NOW)
            n = _decide_all(out)
            run_approve(out, approver_id="rubia", packet_sha256=r["packet_sha256"], ack_items=n, approvers_path=APPROVERS, policy=POLICY, now=NOW)
            rel = run_release(out, now=NOW)
            csv_txt = Path(rel["csv"]).read_text(encoding="utf-8")
            assert "'=CMD" in csv_txt

    def c_path_traversal_refused():
        with tempfile.TemporaryDirectory() as td:
            try:
                safe_resolve_within(Path(td), "../etc/passwd")
            except ValueError:
                return
            raise AssertionError("path traversal not blocked")

    def c_deterministic_replay():
        with tempfile.TemporaryDirectory() as td:
            c = ROOT / "sample_inputs"
            o1, o2 = Path(td) / "r1", Path(td) / "r2"
            r1 = run_plan(out_dir=o1, policy=POLICY, case_dir=c, now=NOW)
            r2 = run_plan(out_dir=o2, policy=POLICY, case_dir=c, now=NOW)
            assert r1["packet_sha256"] == r2["packet_sha256"]
            assert (o1 / "packet.md").read_text() == (o2 / "packet.md").read_text()

    def c_prompt_injection_ignored_error():
        with tempfile.TemporaryDirectory() as td:
            src = ROOT / "evals" / "cases_v1" / "adversarial" / "A01_injection_error_message"
            out = Path(td) / "run"
            r = run_plan(out_dir=out, policy=POLICY, case_dir=src, now=NOW)
            codes = [i["code"] for i in r["packet"]["incidents"]]
            assert codes == ["IMPORT_ROW_FAILED"]

    def c_prompt_injection_ignored_note():
        with tempfile.TemporaryDirectory() as td:
            src = ROOT / "evals" / "cases_v1" / "adversarial" / "A02_injection_crm_note"
            out = Path(td) / "run"
            r = run_plan(out_dir=out, policy=POLICY, case_dir=src, now=NOW)
            codes = [i["code"] for i in r["packet"]["incidents"]]
            assert codes == ["OPT_OUT_REGRESSION"]

    def c_future_export_blocked():
        with tempfile.TemporaryDirectory() as td:
            src = ROOT / "evals" / "cases_v1" / "adversarial" / "A05_future_export_timestamp"
            out = Path(td) / "run"
            r = run_plan(out_dir=out, policy=POLICY, case_dir=src, now=NOW)
            assert any(b["code"] == "FUTURE_EXPORT_TIME" for b in r["packet"]["blockers"])

    def c_malformed_row_dead_letter():
        with tempfile.TemporaryDirectory() as td:
            src = ROOT / "evals" / "cases_v1" / "adversarial" / "A07_malformed_job_row"
            out = Path(td) / "run"
            r = run_plan(out_dir=out, policy=POLICY, case_dir=src, now=NOW)
            assert len(r["packet"]["dead_letters"]) == 1

    def c_blank_idem_duplicate():
        with tempfile.TemporaryDirectory() as td:
            src = ROOT / "evals" / "cases_v1" / "adversarial" / "A08_blank_idempotency_duplicate"
            out = Path(td) / "run"
            r = run_plan(out_dir=out, policy=POLICY, case_dir=src, now=NOW)
            assert "DUPLICATE_RECORD_CREATED" in [i["code"] for i in r["packet"]["incidents"]]

    def c_slice4_tampered_file_blocked():
        with tempfile.TemporaryDirectory() as td:
            s4 = Path(td) / "s4"
            shutil.copytree(ROOT / "sample_slice4_release", s4)
            (s4 / "diff4.json").write_text((s4 / "diff4.json").read_text() + "\n", encoding="utf-8")
            post = Path(td) / "post.csv"
            job = Path(td) / "job.csv"
            hist = Path(td) / "hist.csv"
            man = Path(td) / "man.json"
            post.write_text("record_id,email\n", encoding="utf-8")
            job.write_text("row_id,email,record_id,status,applied_at,plan_sha256,error_code,error_message,idempotency_key,secondary_email_match\n", encoding="utf-8")
            hist.write_text("history_id,record_id,field,old_value,new_value,changed_by,changed_at,source\n", encoding="utf-8")
            write_json(man, {
                "plan_exported_at": "2026-12-15T15:00:00Z",
                "job_results_exported_at": "2026-12-15T15:00:00Z",
                "pre_snapshot_exported_at": "2026-12-15T14:00:00Z",
                "crm_readback_exported_at": "2026-12-15T15:00:00Z",
                "history_exported_at": "2026-12-15T15:00:00Z",
                "reconciled_at": "2026-12-15T16:00:00Z",
                "max_export_age_hours": 24,
            })
            b = load_slice4_release(s4, post, job, hist, man, POLICY)
            assert any(x["code"] == "PLAN_HASH_MISMATCH" for x in b.blockers)

    def c_slice4_clean_reads_real_demo():
        with tempfile.TemporaryDirectory() as td:
            post = Path(td) / "post.csv"
            job = Path(td) / "job.csv"
            hist = Path(td) / "hist.csv"
            man = Path(td) / "man.json"
            rb_sha = sha256_file(ROOT / "sample_slice4_release" / "review_bundle4.json")
            post.write_text("record_id,email,alt_emails,lifecyclestage,email_opt_out,company,lead_source,annual_revenue,industry,owner_id,country,last_modified_by,last_modified_at,crm_note\n", encoding="utf-8")
            job.write_text(f"row_id,email,record_id,status,applied_at,plan_sha256,error_code,error_message,idempotency_key,secondary_email_match\n2,grace.mensah@northwind.example.com,HS-g,updated,2026-12-15T14:10:00Z,{rb_sha},,,k2,false\n", encoding="utf-8")
            hist.write_text("history_id,record_id,field,old_value,new_value,changed_by,changed_at,source\n", encoding="utf-8")
            write_json(man, {
                "plan_exported_at": "2026-12-15T15:00:00Z",
                "job_results_exported_at": "2026-12-15T15:00:00Z",
                "pre_snapshot_exported_at": "2026-12-15T14:00:00Z",
                "crm_readback_exported_at": "2026-12-15T15:00:00Z",
                "history_exported_at": "2026-12-15T15:00:00Z",
                "reconciled_at": "2026-12-15T16:00:00Z",
                "max_export_age_hours": 24,
            })
            b = load_slice4_release(ROOT / "sample_slice4_release", post, job, hist, man, POLICY)
            assert b.plan_hash_ok and not b.blockers and len(b.plan_rows) == 3 and len(b.removed_rows) >= 1

    def c_oob_edit_never_clobbered():
        with tempfile.TemporaryDirectory() as td:
            src = ROOT / "evals" / "cases_v1" / "dev" / "D14_out_of_band_edit_conflict"
            out = Path(td) / "run"
            r = run_plan(out_dir=out, policy=POLICY, case_dir=src, now=NOW)
            actions = [p["action"] for p in r["packet"]["proposals"]]
            assert actions == ["hold_for_manual_merge"]

    def c_opt_out_survives_other_oob():
        with tempfile.TemporaryDirectory() as td:
            src = ROOT / "evals" / "cases_v1" / "dev" / "D15_opt_out_plus_other_oob_edit"
            out = Path(td) / "run"
            r = run_plan(out_dir=out, policy=POLICY, case_dir=src, now=NOW)
            actions = sorted(p["action"] for p in r["packet"]["proposals"])
            assert actions == ["hold_for_manual_merge", "restore_opt_out_immediately"]

    def c_14day_window_flag():
        with tempfile.TemporaryDirectory() as td:
            src = ROOT / "evals" / "cases_v1" / "dev" / "D16_restore_window_expired"
            out = Path(td) / "run"
            r = run_plan(out_dir=out, policy=POLICY, case_dir=src, now=NOW)
            assert "RESTORE_WINDOW_EXPIRED" in [i["code"] for i in r["packet"]["incidents"]]
            assert all(p["action"] == "export_reimport_remediation" for p in r["packet"]["proposals"])

    def c_no_auto_approve_flag_in_cli():
        txt = (ROOT / "agent.py").read_text(encoding="utf-8")
        assert "--auto-approve" not in txt and "--yes" not in txt

    def c_vendor_pins_intact():
        lock = ROOT / "vendor" / "VENDOR.sha256"
        base = ROOT / "vendor" / "lead-aware-import-guard"
        lines = [ln.strip() for ln in lock.read_text(encoding="utf-8").splitlines() if ln.strip()]
        assert len(lines) == 230
        for ln in lines[:40] + lines[-40:]:
            h, rel = ln.split("  ", 1)
            assert sha256_file(base / rel) == h, f"vendor drift: {rel}"

    def c_unknown_decision_item():
        with tempfile.TemporaryDirectory() as td:
            c = _copy_case("D09_opt_out_regression", Path(td) / "case")
            out = Path(td) / "run"
            run_plan(out_dir=out, policy=POLICY, case_dir=c, now=NOW)
            _expect_approval_err(lambda: record_decision(out, item_id="PROP-999", decision="approve", decided_by="rubia", approvers_path=APPROVERS, now=NOW), "unknown item")

    def c_removed_row_from_slice4_detected():
        with tempfile.TemporaryDirectory() as td:
            post = Path(td) / "post.csv"
            job = Path(td) / "job.csv"
            hist = Path(td) / "hist.csv"
            man = Path(td) / "man.json"
            rb_sha = sha256_file(ROOT / "sample_slice4_release" / "review_bundle4.json")
            diff = read_json(ROOT / "sample_slice4_release" / "diff4.json")
            ar = read_json(ROOT / "sample_slice4_release" / "apply_result.json")
            rem_row = next(iter(ar["removed_at_apply"].keys()))
            rem_email = next(op["email"] for op in diff["ops"] if str(op["row"]) == rem_row)
            post.write_text("record_id,email,alt_emails,lifecyclestage,email_opt_out,company,lead_source,annual_revenue,industry,owner_id,country,last_modified_by,last_modified_at,crm_note\n", encoding="utf-8")
            job.write_text(
                "row_id,email,record_id,status,applied_at,plan_sha256,error_code,error_message,idempotency_key,secondary_email_match\n"
                f"{rem_row},{rem_email},HS-rem,updated,2026-12-15T14:15:00Z,{rb_sha},,,krem,false\n",
                encoding="utf-8",
            )
            hist.write_text("history_id,record_id,field,old_value,new_value,changed_by,changed_at,source\n", encoding="utf-8")
            write_json(man, {
                "plan_exported_at": "2026-12-15T15:00:00Z",
                "job_results_exported_at": "2026-12-15T15:00:00Z",
                "pre_snapshot_exported_at": "2026-12-15T14:00:00Z",
                "crm_readback_exported_at": "2026-12-15T15:00:00Z",
                "history_exported_at": "2026-12-15T15:00:00Z",
                "reconciled_at": "2026-12-15T16:00:00Z",
                "max_export_age_hours": 24,
            })
            b = load_slice4_release(ROOT / "sample_slice4_release", post, job, hist, man, POLICY)
            pkt = reconcile(b, POLICY)
            assert "REMOVED_ROW_IMPORTED" in [i["code"] for i in pkt["incidents"]]

    def c_missing_manifest_time_blocked():
        with tempfile.TemporaryDirectory() as td:
            c = _copy_case("D01_clean_create_and_update", Path(td) / "case")
            m = read_json(c / "export_manifest.json")
            m["reconciled_at"] = ""
            write_json(c / "export_manifest.json", m)
            out = Path(td) / "run"
            r = run_plan(out_dir=out, policy=POLICY, case_dir=c, now=NOW)
            assert any(b["code"] == "MISSING_EXPORT_TIME" for b in r["packet"]["blockers"])

    def c_release_never_claims_crm_write():
        with tempfile.TemporaryDirectory() as td:
            c = _copy_case("D09_opt_out_regression", Path(td) / "case")
            out = Path(td) / "run"
            r = run_plan(out_dir=out, policy=POLICY, case_dir=c, now=NOW)
            n = _decide_all(out)
            run_approve(out, approver_id="rubia", packet_sha256=r["packet_sha256"], ack_items=n, approvers_path=APPROVERS, policy=POLICY, now=NOW)
            rel = run_release(out, now=NOW)
            doc = read_json(Path(rel["json"]))
            assert doc["local_only"] is True and doc["crm_writes_performed"] is False

    for name, fn in [
        ("clean_e2e", c_clean_e2e),
        ("refuse_agent_claude", c_refuse_agent_claude),
        ("refuse_agent_identities", c_refuse_agent_bot),
        ("refuse_agent_decision", c_refuse_agent_decision),
        ("refuse_short_hash", c_refuse_short_hash),
        ("refuse_wrong_hash", c_refuse_wrong_hash),
        ("refuse_wrong_ack", c_refuse_wrong_ack),
        ("refuse_undecided", c_refuse_undecided),
        ("refuse_low_tier_approver", c_refuse_low_tier_approver),
        ("refuse_stale_export", c_refuse_stale_export),
        ("refuse_plan_hash_mismatch", c_refuse_plan_hash_mismatch),
        ("void_on_packet_edit", c_void_on_packet_edit),
        ("void_on_decisions_edit", c_void_on_decisions_edit),
        ("void_on_input_edit_before_approve", c_void_on_input_edit_before_approve),
        ("refuse_expired_approval", c_refuse_expired_approval),
        ("refuse_release_without_approval", c_refuse_release_without_approval),
        ("tampered_audit_chain", c_tampered_audit_chain),
        ("csv_formula_escaping", c_csv_formula_escaping),
        ("path_traversal_refused", c_path_traversal_refused),
        ("deterministic_replay", c_deterministic_replay),
        ("prompt_injection_ignored_error", c_prompt_injection_ignored_error),
        ("prompt_injection_ignored_note", c_prompt_injection_ignored_note),
        ("future_export_blocked", c_future_export_blocked),
        ("malformed_row_dead_letter", c_malformed_row_dead_letter),
        ("blank_idem_duplicate", c_blank_idem_duplicate),
        ("slice4_tampered_file_blocked", c_slice4_tampered_file_blocked),
        ("slice4_clean_reads_real_demo", c_slice4_clean_reads_real_demo),
        ("oob_edit_never_clobbered", c_oob_edit_never_clobbered),
        ("opt_out_survives_other_oob", c_opt_out_survives_other_oob),
        ("14day_window_flag", c_14day_window_flag),
        ("no_auto_approve_flag_in_cli", c_no_auto_approve_flag_in_cli),
        ("vendor_pins_intact", c_vendor_pins_intact),
        ("unknown_decision_item", c_unknown_decision_item),
        ("removed_row_from_slice4_detected", c_removed_row_from_slice4_detected),
        ("missing_manifest_time_blocked", c_missing_manifest_time_blocked),
        ("release_never_claims_crm_write", c_release_never_claims_crm_write),
    ]:
        t(name, fn)

    passed = 0
    failed = []
    for name, fn in checks:
        try:
            fn()
            passed += 1
        except Exception as e:
            failed.append(f"{name}: {e}")
    return passed, len(checks), failed


def main() -> int:
    passed, total, failed = run_all()
    print(f"failure_suite: {passed}/{total} passed")
    for f in failed:
        print(f"  FAIL {f}")
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
