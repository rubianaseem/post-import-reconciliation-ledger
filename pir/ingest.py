"""Loads standalone approved import plans OR slice 4 release folders, plus CRM/job/history exports."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .util import norm_email, parse_dt, read_csv_rows, read_json, safe_resolve_within, sha256_bytes, sha256_file, sha256_obj

VALID_JOB_STATUSES = {"created", "updated", "failed", "skipped", "unprocessed"}


@dataclass
class BundleInput:
    source_mode: str  # "standalone" | "slice4"
    import_id: str
    approved: bool
    approved_by: str
    approved_at: datetime | None
    expires_at: datetime | None
    plan_sha256: str
    expected_plan_sha256: str
    plan_hash_ok: bool
    plan_rows: list[dict[str, Any]]
    removed_rows: list[dict[str, Any]]
    pre_crm: list[dict[str, str]]
    post_crm: list[dict[str, str]]
    job_rows: list[dict[str, str]]
    history_rows: list[dict[str, str]]
    dead_letters: list[dict[str, Any]]
    manifest: dict[str, Any]
    reconciled_at: datetime | None
    blockers: list[dict[str, str]] = field(default_factory=list)
    input_hashes: dict[str, str] = field(default_factory=dict)


def _verify_hash_chain_generic(path: Path) -> tuple[bool, str]:
    if not path.exists():
        return False, "trace4.jsonl missing"
    lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    if not lines:
        return False, "trace4.jsonl empty"
    prev = None
    for idx, ln in enumerate(lines, start=1):
        try:
            obj = json.loads(ln)
        except json.JSONDecodeError as e:
            return False, f"trace4.jsonl bad JSON line {idx}: {e}"
        if "prev_hash" in obj and "hash" in obj:
            if idx == 1:
                if obj["prev_hash"] not in ("0" * 64, "", None):
                    return False, f"trace4.jsonl bad genesis line {idx}"
            elif obj["prev_hash"] != prev:
                return False, f"trace4.jsonl chain break line {idx}"
            body = {k: v for k, v in obj.items() if k != "hash"}
            canon_body = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
            # Slice 4 (ccp.audit) uses sha256(prev_hash + canonical_json(body))
            h_ccp = sha256_bytes((str(obj["prev_hash"]) + canon_body).encode("utf-8"))
            h_plain = sha256_bytes(json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8"))
            if obj["hash"] not in (h_ccp, h_plain):
                return False, f"trace4.jsonl hash mismatch line {idx}"
            prev = obj["hash"]
        elif "prev" in obj and "hash" in obj:
            if idx > 1 and obj["prev"] != prev:
                return False, f"trace4.jsonl chain break line {idx}"
            prev = obj["hash"]
    return True, "ok"


def check_freshness(manifest: dict[str, Any], policy: dict[str, Any]) -> tuple[datetime | None, list[dict[str, str]]]:
    blockers: list[dict[str, str]] = []
    reconciled_at = parse_dt(str(manifest.get("reconciled_at", "")))
    if reconciled_at is None:
        blockers.append({"code": "MISSING_EXPORT_TIME", "detail": "reconciled_at missing or invalid"})
        return None, blockers
    max_age_h = float(manifest.get("max_export_age_hours", policy.get("max_export_age_hours", 24)))
    required_keys = [
        "plan_exported_at",
        "job_results_exported_at",
        "pre_snapshot_exported_at",
        "crm_readback_exported_at",
        "history_exported_at",
    ]
    for k in required_keys:
        raw = str(manifest.get(k, "")).strip()
        if not raw:
            blockers.append({"code": "MISSING_EXPORT_TIME", "detail": f"{k} is missing"})
            continue
        dt = parse_dt(raw)
        if dt is None:
            blockers.append({"code": "MISSING_EXPORT_TIME", "detail": f"{k} is invalid: {raw}"})
            continue
        if dt > reconciled_at + timedelta(minutes=5):
            blockers.append({"code": "FUTURE_EXPORT_TIME", "detail": f"{k} ({raw}) is after reconciled_at"})
            continue
        age_h = (reconciled_at - dt).total_seconds() / 3600.0
        if age_h > max_age_h:
            blockers.append({"code": "STALE_EXPORT", "detail": f"{k} is {age_h:.1f}h old (max {max_age_h:.1f}h)"})
    return reconciled_at, blockers


def parse_job_results(raw_rows: list[dict[str, str]]) -> tuple[list[dict[str, str]], list[dict[str, Any]]]:
    good: list[dict[str, str]] = []
    dead: list[dict[str, Any]] = []
    for idx, r in enumerate(raw_rows, start=1):
        status = (r.get("status") or "").strip().lower()
        email = norm_email(r.get("email"))
        applied_at = parse_dt(r.get("applied_at"))
        reasons = []
        if status not in VALID_JOB_STATUSES:
            reasons.append(f"invalid status '{status}'")
        if not email and status in {"created", "updated"}:
            reasons.append("missing email on applied row")
        if applied_at is None:
            reasons.append(f"invalid applied_at '{r.get('applied_at', '')}'")
        if reasons:
            dead.append({"line": idx, "reason": "; ".join(reasons), "raw": dict(r)})
            continue
        norm = dict(r)
        norm["email"] = email
        norm["status"] = status
        norm["applied_at_iso"] = applied_at.strftime("%Y-%m-%dT%H:%M:%SZ")
        good.append(norm)
    return good, dead


def load_standalone(case_dir: Path, policy: dict[str, Any]) -> BundleInput:
    plan_path = safe_resolve_within(case_dir, "approved_plan.json")
    pre_path = safe_resolve_within(case_dir, "pre_import_crm.csv")
    post_path = safe_resolve_within(case_dir, "post_import_crm.csv")
    job_path = safe_resolve_within(case_dir, "import_job_results.csv")
    hist_path = safe_resolve_within(case_dir, "property_history.csv")
    man_path = safe_resolve_within(case_dir, "export_manifest.json")

    plan_doc = read_json(plan_path)
    expected_hash = str(plan_doc.get("expected_plan_sha256", "")).strip()
    body = {k: v for k, v in plan_doc.items() if k != "expected_plan_sha256"}
    real_hash = sha256_obj(body)
    plan_hash_ok = bool(expected_hash) and len(expected_hash) == 64 and real_hash == expected_hash

    manifest = read_json(man_path)
    reconciled_at, blockers = check_freshness(manifest, policy)
    if not plan_doc.get("approved", False):
        blockers.append({"code": "UNAPPROVED_IMPORT_RUN", "detail": "approved_plan.json has approved=false"})
    if not plan_hash_ok:
        blockers.append({"code": "PLAN_HASH_MISMATCH", "detail": f"computed {real_hash[:12]} != expected {expected_hash[:12]}"})

    raw_jobs = read_csv_rows(job_path)
    good_jobs, dead_letters = parse_job_results(raw_jobs)

    hashes = {}
    for p in (plan_path, pre_path, post_path, job_path, hist_path, man_path):
        if p.exists():
            hashes[p.name] = sha256_file(p)

    return BundleInput(
        source_mode="standalone",
        import_id=str(plan_doc.get("import_id", case_dir.name)),
        approved=bool(plan_doc.get("approved", False)),
        approved_by=str(plan_doc.get("approved_by", "")),
        approved_at=parse_dt(str(plan_doc.get("approved_at", ""))),
        expires_at=parse_dt(str(plan_doc.get("expires_at", ""))),
        plan_sha256=real_hash,
        expected_plan_sha256=expected_hash,
        plan_hash_ok=plan_hash_ok,
        plan_rows=list(plan_doc.get("rows", [])),
        removed_rows=list(plan_doc.get("removed_rows", [])),
        pre_crm=read_csv_rows(pre_path),
        post_crm=read_csv_rows(post_path),
        job_rows=good_jobs,
        history_rows=read_csv_rows(hist_path),
        dead_letters=dead_letters,
        manifest=manifest,
        reconciled_at=reconciled_at,
        blockers=blockers,
        input_hashes=hashes,
    )


def load_slice4_release(
    release_dir: Path,
    post_crm_path: Path,
    job_results_path: Path,
    history_path: Path,
    manifest_path: Path,
    policy: dict[str, Any],
) -> BundleInput:
    """Verify and load a lead-aware-import-guard (F2 slice 4) release folder."""
    rb_path = safe_resolve_within(release_dir, "review_bundle4.json")
    ap_path = safe_resolve_within(release_dir, "approval4.json")
    ar_path = safe_resolve_within(release_dir, "apply_result.json")
    diff_path = safe_resolve_within(release_dir, "diff4.json")
    roll_path = safe_resolve_within(release_dir, "rollback_bundle.json")
    trace_path = safe_resolve_within(release_dir, "trace4.jsonl")

    blockers: list[dict[str, str]] = []
    rb = read_json(rb_path)
    ap = read_json(ap_path)
    ar = read_json(ar_path)
    diff = read_json(diff_path)
    roll = read_json(roll_path)

    rb_sha = sha256_file(rb_path)
    ap_sha = str(ap.get("bundle_sha256", "")).strip()
    roll_sha = str(roll.get("bundle_sha256", "")).strip()
    plan_hash_ok = (rb_sha == ap_sha) and (not roll_sha or rb_sha == roll_sha)
    if not plan_hash_ok:
        blockers.append({"code": "PLAN_HASH_MISMATCH", "detail": f"review_bundle4.json sha {rb_sha[:12]} != approval/rollback sha"})

    for rel, expected in rb.get("files", {}).items():
        if rel.startswith("slice3/"):
            continue
        p = safe_resolve_within(release_dir, rel)
        if not p.exists():
            blockers.append({"code": "SLICE4_FILE_MISSING", "detail": f"missing {rel}"})
        elif sha256_file(p) != expected:
            blockers.append({"code": "PLAN_HASH_MISMATCH", "detail": f"tampered slice 4 file {rel}"})

    tr_ok, tr_msg = _verify_hash_chain_generic(trace_path)
    if not tr_ok:
        blockers.append({"code": "SLICE4_TRACE_INVALID", "detail": tr_msg})

    applied_set = set(int(r) for r in ar.get("applied_rows", []))
    removed_at_apply = {int(k): str(v) for k, v in ar.get("removed_at_apply", {}).items()}
    row_writes: dict[int, dict[str, Any]] = {}
    for op in diff.get("ops", []):
        rn = int(op["row"])
        em = norm_email(op.get("email"))
        entry = row_writes.setdefault(rn, {"row_id": str(rn), "email": em, "action": "update", "writes": {}})
        entry["writes"][op["property"]] = str(op.get("after", ""))

    plan_rows: list[dict[str, Any]] = []
    removed_rows: list[dict[str, Any]] = []
    for rn, entry in sorted(row_writes.items()):
        if rn in removed_at_apply:
            removed_rows.append({"row_id": str(rn), "email": entry["email"], "reason": removed_at_apply[rn]})
        elif rn in applied_set:
            plan_rows.append(entry)
    for rn in diff.get("held_rows_coverage", []):
        if int(rn) not in removed_at_apply and int(rn) not in applied_set:
            removed_rows.append({"row_id": str(rn), "email": f"held-row-{rn}", "reason": "HELD_COVERAGE_AT_PLAN"})

    pre_crm: list[dict[str, str]] = []
    for em, vals in sorted(roll.get("pre_state", {}).get("records", {}).items()):
        pre_crm.append({
            "record_id": str(vals.get("record_id", f"HS-{em.split('@')[0]}")),
            "email": norm_email(em),
            "alt_emails": str(vals.get("alt_emails", "")),
            "lifecyclestage": str(vals.get("lifecyclestage", "")),
            "email_opt_out": str(vals.get("hs_email_optout", vals.get("email_opt_out", "false"))),
            "company": str(vals.get("company", "")),
            "lead_source": str(vals.get("lead_source", "")),
            "annual_revenue": str(vals.get("annual_revenue", "")),
            "industry": str(vals.get("industry", "")),
            "owner_id": str(vals.get("owner_id", "")),
            "country": str(vals.get("country", "")),
            "last_modified_by": "pre-import-snapshot",
            "last_modified_at": "",
            "crm_note": "",
        })

    manifest = read_json(manifest_path)
    reconciled_at, fresh_blockers = check_freshness(manifest, policy)
    blockers.extend(fresh_blockers)

    good_jobs, dead_letters = parse_job_results(read_csv_rows(job_results_path))
    hashes = {
        "slice4/review_bundle4.json": rb_sha,
        "slice4/approval4.json": sha256_file(ap_path),
        "slice4/apply_result.json": sha256_file(ar_path),
        "slice4/diff4.json": sha256_file(diff_path),
        "slice4/rollback_bundle.json": sha256_file(roll_path),
        "slice4/trace4.jsonl": sha256_file(trace_path),
        post_crm_path.name: sha256_file(post_crm_path),
        job_results_path.name: sha256_file(job_results_path),
        history_path.name: sha256_file(history_path),
        manifest_path.name: sha256_file(manifest_path),
    }

    return BundleInput(
        source_mode="slice4",
        import_id=str(rb.get("run_id", release_dir.name)),
        approved=bool(ap.get("approver")) and plan_hash_ok,
        approved_by=str(ap.get("approver", "")),
        approved_at=parse_dt(str(ap.get("approved_at", ""))),
        expires_at=parse_dt(str(ap.get("expires_at", ""))),
        plan_sha256=rb_sha,
        expected_plan_sha256=ap_sha,
        plan_hash_ok=plan_hash_ok,
        plan_rows=plan_rows,
        removed_rows=removed_rows,
        pre_crm=pre_crm,
        post_crm=read_csv_rows(post_crm_path),
        job_rows=good_jobs,
        history_rows=read_csv_rows(history_path),
        dead_letters=dead_letters,
        manifest=manifest,
        reconciled_at=reconciled_at,
        blockers=blockers,
        input_hashes=hashes,
    )
