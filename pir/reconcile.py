"""Deterministic post-import reconciliation engine, safe rollback proposer, and comparison baselines."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from typing import Any

from .ingest import BundleInput
from .util import norm_bool, norm_email, parse_dt


def _canon_stage(raw: str, policy: dict[str, Any]) -> str:
    s = (raw or "").strip().lower().replace(" ", "").replace("_", "")
    aliases = {k.lower(): v.lower() for k, v in policy.get("lifecycle_aliases", {}).items()}
    return aliases.get(s, s)


def _stage_rank(raw: str, policy: dict[str, Any]) -> int | None:
    order = [x.lower() for x in policy.get("lifecycle_order", [])]
    canon = _canon_stage(raw, policy)
    if canon in order:
        return order.index(canon)
    return None


def _norm_field(field: str, val: str, policy: dict[str, Any]) -> str:
    if field == "lifecyclestage":
        return _canon_stage(val, policy)
    if field == "email_opt_out":
        t = {x.lower() for x in policy.get("opt_out_true_values", [])}
        return "true" if norm_bool(val, t) else "false"
    return (val or "").strip()


def _parse_alt_emails(raw: str) -> set[str]:
    out = set()
    for part in (raw or "").replace(";", ",").split(","):
        em = norm_email(part)
        if em:
            out.add(em)
    return out


def reconcile(bundle: BundleInput, policy: dict[str, Any]) -> dict[str, Any]:
    true_vals = {x.lower() for x in policy.get("opt_out_true_values", [])}
    tracked = list(policy.get("tracked_fields", []))
    restore_days = float(policy.get("hubspot_restore_window_days", 14))
    reconciled_at = bundle.reconciled_at

    pre_by_id: dict[str, dict[str, str]] = {}
    pre_by_email: dict[str, dict[str, str]] = {}
    pre_by_alt: dict[str, dict[str, str]] = {}
    for r in bundle.pre_crm:
        rid = r.get("record_id", "")
        em = norm_email(r.get("email"))
        if rid:
            pre_by_id[rid] = r
        if em:
            pre_by_email[em] = r
        for alt in _parse_alt_emails(r.get("alt_emails", "")):
            pre_by_alt[alt] = r

    post_by_id: dict[str, dict[str, str]] = {}
    post_by_email: dict[str, list[dict[str, str]]] = defaultdict(list)
    for r in bundle.post_crm:
        rid = r.get("record_id", "")
        em = norm_email(r.get("email"))
        if rid:
            post_by_id[rid] = r
        if em:
            post_by_email[em].append(r)

    parsed_history: list[tuple[datetime, dict[str, str]]] = []
    for h in bundle.history_rows:
        dt = parse_dt(h.get("changed_at"))
        if dt is not None:
            parsed_history.append((dt, h))
    parsed_history.sort(key=lambda x: x[0])

    plan_by_email: dict[str, dict[str, Any]] = {}
    plan_by_row: dict[str, dict[str, Any]] = {}
    for pr in bundle.plan_rows:
        em = norm_email(pr.get("email"))
        if em:
            plan_by_email[em] = pr
        if pr.get("row_id"):
            plan_by_row[str(pr["row_id"])] = pr

    removed_by_email: dict[str, dict[str, Any]] = {}
    removed_by_row: dict[str, dict[str, Any]] = {}
    for rr in bundle.removed_rows:
        em = norm_email(rr.get("email"))
        if em:
            removed_by_email[em] = rr
        if rr.get("row_id"):
            removed_by_row[str(rr["row_id"])] = rr

    seen_idem: dict[str, dict[str, str]] = {}
    deduped_jobs: list[dict[str, str]] = []
    replays: list[dict[str, str]] = []
    for jr in bundle.job_rows:
        key = (jr.get("idempotency_key") or "").strip()
        if key:
            if key in seen_idem:
                replays.append({"idempotency_key": key, "email": jr["email"], "record_id": jr.get("record_id", "")})
                continue
            seen_idem[key] = jr
        deduped_jobs.append(jr)

    incidents: list[dict[str, Any]] = []
    proposals: list[dict[str, Any]] = []
    review_items: list[dict[str, Any]] = []
    extra_blockers: list[dict[str, str]] = []
    incident_seq = 0
    prop_seq = 0

    def add_incident(code: str, severity: str, email: str, record_id: str, detail: str, field: str = "", before: str = "", after: str = "", expected: str = "", window_expired: bool = False) -> dict[str, Any]:
        nonlocal incident_seq
        incident_seq += 1
        item = {
            "incident_id": f"INC-{incident_seq:03d}",
            "code": code,
            "severity": severity,
            "email": email,
            "record_id": record_id,
            "field": field,
            "before": before,
            "after": after,
            "expected": expected,
            "detail": detail,
            "window_expired": window_expired,
        }
        incidents.append(item)
        return item

    def add_proposal(action: str, priority: str, email: str, record_id: str, field: str, restore_to: str, current_val: str, reason: str, incident_id: str) -> dict[str, Any]:
        nonlocal prop_seq
        prop_seq += 1
        p = {
            "proposal_id": f"PROP-{prop_seq:03d}",
            "action": action,
            "priority": priority,
            "email": email,
            "record_id": record_id,
            "field": field,
            "current_value": current_val,
            "proposed_value": restore_to,
            "reason": reason,
            "incident_id": incident_id,
            "requires_human_review": True,
        }
        proposals.append(p)
        review_items.append({
            "item_id": p["proposal_id"],
            "kind": action,
            "priority": priority,
            "record_id": record_id,
            "email": email,
            "field": field,
            "summary": reason,
            "status": "pending",
        })
        return p

    def is_window_expired(applied_dt: datetime | None) -> bool:
        if applied_dt is None or reconciled_at is None:
            return False
        age_days = (reconciled_at - applied_dt).total_seconds() / 86400.0
        return age_days > restore_days

    def oob_edits_for(record_id: str, applied_dt: datetime | None) -> dict[str, list[dict[str, str]]]:
        by_field: dict[str, list[dict[str, str]]] = defaultdict(list)
        if not record_id or applied_dt is None:
            return by_field
        for dt, h in parsed_history:
            if h.get("record_id") != record_id:
                continue
            src = (h.get("source") or "").strip().lower()
            who = (h.get("changed_by") or "").strip().lower()
            if src == "import" or who == "import-job":
                continue
            if dt > applied_dt:
                by_field[h.get("field", "")].append(h)
        return by_field

    def propose_restore_field(email: str, rid: str, field: str, before: str, after: str, reason: str, inc_id: str, expired: bool, oob_map: dict[str, list[dict[str, str]]]) -> None:
        if field == "email_opt_out":
            add_proposal("restore_opt_out_immediately", "critical", email, rid, field, before, after, reason, inc_id)
            return
        if field in oob_map:
            return
        if expired:
            add_proposal("export_reimport_remediation", "high", email, rid, field, before, after,
                         f"{reason}; import exceeds {int(restore_days)}-day HubSpot native restore window", inc_id)
        else:
            add_proposal("restore_field_value", "high" if field in policy.get("protected_fields", []) else "medium",
                         email, rid, field, before, after, reason, inc_id)

    creates_by_email: dict[str, list[dict[str, str]]] = defaultdict(list)
    seen_plan_rows: set[str] = set()
    plan_level_incident_emitted = False

    if not bundle.plan_hash_ok:
        add_incident("PLAN_HASH_MISMATCH", "critical", "*", "*", "approved_plan.json hash does not match expected_plan_sha256")
        plan_level_incident_emitted = True
    if not bundle.approved:
        add_incident("UNAPPROVED_IMPORT_RUN", "critical", "*", "*", "import ran without an approved plan flag")
        plan_level_incident_emitted = True

    for jr in deduped_jobs:
        em = jr["email"]
        rid = jr.get("record_id", "")
        row_id = str(jr.get("row_id", ""))
        status = jr["status"]
        applied_dt = parse_dt(jr.get("applied_at_iso") or jr.get("applied_at"))
        expired = is_window_expired(applied_dt)
        job_hash = (jr.get("plan_sha256") or "").strip()
        is_secondary = norm_bool(jr.get("secondary_email_match", ""), true_vals)

        if status == "created":
            creates_by_email[em].append(jr)

        pr = plan_by_email.get(em) or plan_by_row.get(row_id)
        rr = removed_by_email.get(em) or removed_by_row.get(row_id)
        if pr:
            seen_plan_rows.add(str(pr.get("row_id", "")))

        applied = status in {"created", "updated"}
        row_oob = oob_edits_for(rid, applied_dt) if applied else {}
        pre_r = pre_by_id.get(rid) or pre_by_email.get(em) or pre_by_alt.get(em)
        post_r = post_by_id.get(rid) or (post_by_email.get(em)[0] if post_by_email.get(em) else None)
        restored_any_for_row = False

        if applied and bundle.plan_hash_ok and job_hash and job_hash != bundle.plan_sha256:
            inc = add_incident("PLAN_HASH_MISMATCH", "critical", em, rid, f"job ran plan {job_hash[:12]} != approved {bundle.plan_sha256[:12]}")
            extra_blockers.append({"code": "PLAN_HASH_MISMATCH", "detail": f"job row {row_id} ran plan {job_hash[:12]} != approved {bundle.plan_sha256[:12]}"})
            propose_restore_field(em, rid, "record", "pre_import_state", "post_import_state",
                                  "Job ran a different plan hash than approved", inc["incident_id"], expired, row_oob)
            restored_any_for_row = True

        if applied and not bundle.approved:
            propose_restore_field(em, rid, "record", "pre_import_state", "post_import_state",
                                  "Row was modified by an unapproved import run",
                                  incidents[0]["incident_id"] if incidents else "INC-000", expired, row_oob)
            restored_any_for_row = True

        if applied and plan_level_incident_emitted and not restored_any_for_row and not bundle.plan_hash_ok:
            propose_restore_field(em, rid, "record", "pre_import_state", "post_import_state",
                                  "Plan hash mismatch on approved plan",
                                  incidents[0]["incident_id"], expired, row_oob)
            restored_any_for_row = True

        if applied and bundle.approved and bundle.approved_at and applied_dt and applied_dt < bundle.approved_at:
            inc = add_incident("IMPORT_BEFORE_APPROVAL", "critical", em, rid,
                               f"applied at {jr['applied_at_iso']} before approval {bundle.approved_at.isoformat()}")
            propose_restore_field(em, rid, "record", "pre_import_state", "post_import_state",
                                  "Import applied before approval timestamp", inc["incident_id"], expired, row_oob)
            restored_any_for_row = True

        if applied and bundle.approved and bundle.expires_at and applied_dt and applied_dt > bundle.expires_at:
            inc = add_incident("IMPORT_AFTER_APPROVAL_EXPIRY", "critical", em, rid,
                               f"applied at {jr['applied_at_iso']} after expiry {bundle.expires_at.isoformat()}")
            propose_restore_field(em, rid, "record", "pre_import_state", "post_import_state",
                                  "Import applied after approval expired", inc["incident_id"], expired, row_oob)
            restored_any_for_row = True

        if status == "failed":
            inc = add_incident("IMPORT_ROW_FAILED", "medium", em, rid,
                               f"error_code={jr.get('error_code', '')} (untrusted error text omitted from rules)")
            add_proposal("retry_failed_row_review", "medium", em, rid, "row", "fix_and_reimport", "failed",
                         f"Row {row_id} failed ({jr.get('error_code', 'unknown')}); review before re-import", inc["incident_id"])
            continue

        if status == "unprocessed":
            inc = add_incident("IMPORT_ROW_UNPROCESSED", "medium", em, rid,
                               f"error_code={jr.get('error_code', '')}; row left unprocessed")
            add_proposal("retry_failed_row_review", "medium", em, rid, "row", "inspect_and_reimport", "unprocessed",
                         f"Row {row_id} unprocessed ({jr.get('error_code', 'unknown')})", inc["incident_id"])
            continue

        if status == "skipped":
            continue

        if rr is not None and applied:
            inc = add_incident("REMOVED_ROW_IMPORTED", "critical", em, rid,
                               f"row {row_id} was removed/held ({rr.get('reason', '')}) yet landed in CRM")
            propose_restore_field(em, rid, "record", "pre_import_state", "post_import_state",
                                  f"Removed row ({rr.get('reason', '')}) was imported", inc["incident_id"], expired, row_oob)
            continue

        if pr is None and applied:
            inc = add_incident("UNPLANNED_RECORD_TOUCHED", "high", em, rid,
                               f"row {row_id} modified/created {rid} with no matching approved plan row")
            add_proposal("review_unplanned_record", "high", em, rid, "record", "review_or_revert", status,
                         f"Record {rid} touched by import with no approved plan row", inc["incident_id"])
            continue

        if pre_r and post_r and pr is not None:
            approved_writes = {k: str(v) for k, v in pr.get("writes", {}).items()}
            window_flag_needed = False

            for oob_field, edits in sorted(row_oob.items()):
                last = edits[-1]
                inc = add_incident(
                    "OUT_OF_BAND_EDIT_CONFLICT", "high", em, rid,
                    f"{oob_field} edited after import by {last.get('changed_by', 'unknown')} ({last.get('source', '')})",
                    field=oob_field, before=last.get("old_value", ""), after=last.get("new_value", ""),
                )
                add_proposal(
                    "hold_for_manual_merge", "high", em, rid, oob_field,
                    "manual_decision", last.get("new_value", ""),
                    f"Do not auto-rollback {oob_field}: edited out-of-band by {last.get('changed_by', 'unknown')} after import",
                    inc["incident_id"],
                )

            if is_secondary:
                changed_any = False
                for f in tracked:
                    if _norm_field(f, pre_r.get(f, ""), policy) != _norm_field(f, post_r.get(f, ""), policy):
                        changed_any = True
                        if f not in row_oob:
                            inc = add_incident(
                                "SECONDARY_EMAIL_OVERWRITE", "high", em, rid,
                                f"secondary email matched existing record {rid} and modified {f}",
                                field=f, before=pre_r.get(f, ""), after=post_r.get(f, ""),
                            )
                            propose_restore_field(em, rid, f, pre_r.get(f, ""), post_r.get(f, ""),
                                                  f"Secondary email match mutated {f} on existing record {rid}",
                                                  inc["incident_id"], expired, row_oob)
                            if expired:
                                window_flag_needed = True
                if changed_any and window_flag_needed:
                    add_incident("RESTORE_WINDOW_EXPIRED", "high", em, rid,
                                 f"import older than {int(restore_days)} days; HubSpot native restore unavailable",
                                 window_expired=True)
                continue

            for f in tracked:
                if f in row_oob:
                    continue
                pre_v = pre_r.get(f, "")
                post_v = post_r.get(f, "")
                pre_n = _norm_field(f, pre_v, policy)
                post_n = _norm_field(f, post_v, policy)
                if pre_n == post_n:
                    continue

                if f in approved_writes:
                    exp_n = _norm_field(f, approved_writes[f], policy)
                    if post_n == exp_n:
                        if f == "email_opt_out" and pre_n == "true" and post_n == "false":
                            inc = add_incident("OPT_OUT_REGRESSION", "critical", em, rid,
                                               "email_opt_out flipped from true to false",
                                               field=f, before=pre_v, after=post_v, expected="true", window_expired=expired)
                            propose_restore_field(em, rid, f, "true", post_v, "Opt-out must remain sticky", inc["incident_id"], expired, row_oob)
                        elif f == "lifecyclestage":
                            r_pre = _stage_rank(pre_v, policy)
                            r_post = _stage_rank(post_v, policy)
                            if r_pre is not None and r_post is not None and r_post < r_pre:
                                inc = add_incident("LIFECYCLE_STAGE_REGRESSION", "high", em, rid,
                                                   f"lifecyclestage regressed {pre_v} -> {post_v}",
                                                   field=f, before=pre_v, after=post_v, expected=pre_v, window_expired=expired)
                                propose_restore_field(em, rid, f, pre_v, post_v, f"Lifecycle regressed {pre_v} -> {post_v}", inc["incident_id"], expired, row_oob)
                                if expired:
                                    window_flag_needed = True
                        continue

                if f == "email_opt_out" and pre_n == "true" and post_n == "false":
                    inc = add_incident("OPT_OUT_REGRESSION", "critical", em, rid,
                                       "email_opt_out flipped from true to false",
                                       field=f, before=pre_v, after=post_v, expected="true", window_expired=expired)
                    propose_restore_field(em, rid, f, "true", post_v, "Restore sticky opt-out immediately", inc["incident_id"], expired, row_oob)
                elif f == "lifecyclestage":
                    r_pre = _stage_rank(pre_v, policy)
                    r_post = _stage_rank(post_v, policy)
                    if r_pre is not None and r_post is not None and r_post < r_pre:
                        inc = add_incident("LIFECYCLE_STAGE_REGRESSION", "high", em, rid,
                                           f"lifecyclestage regressed {pre_v} -> {post_v}",
                                           field=f, before=pre_v, after=post_v, expected=pre_v, window_expired=expired)
                        propose_restore_field(em, rid, f, pre_v, post_v, f"Lifecycle regressed {pre_v} -> {post_v}", inc["incident_id"], expired, row_oob)
                    else:
                        inc = add_incident("UNEXPECTED_FIELD_OVERWRITE", "high", em, rid,
                                           f"unexpected change to {f}: {pre_v!r} -> {post_v!r}",
                                           field=f, before=pre_v, after=post_v, expected=approved_writes.get(f, pre_v), window_expired=expired)
                        propose_restore_field(em, rid, f, pre_v, post_v, f"Unexpected overwrite on {f}", inc["incident_id"], expired, row_oob)
                    if expired:
                        window_flag_needed = True
                elif pre_v.strip() and not post_v.strip():
                    inc = add_incident("BLANK_OVERWROTE_VALUE", "high", em, rid,
                                       f"blank value wiped existing {f}={pre_v!r}",
                                       field=f, before=pre_v, after="", expected=pre_v, window_expired=expired)
                    propose_restore_field(em, rid, f, pre_v, "", f"Blank cell overwrote {f}={pre_v}", inc["incident_id"], expired, row_oob)
                    if expired:
                        window_flag_needed = True
                else:
                    inc = add_incident("UNEXPECTED_FIELD_OVERWRITE", "high", em, rid,
                                       f"unexpected change to {f}: {pre_v!r} -> {post_v!r}",
                                       field=f, before=pre_v, after=post_v, expected=approved_writes.get(f, pre_v), window_expired=expired)
                    propose_restore_field(em, rid, f, pre_v, post_v, f"Unexpected overwrite on {f}", inc["incident_id"], expired, row_oob)
                    if expired:
                        window_flag_needed = True

            if window_flag_needed:
                add_incident("RESTORE_WINDOW_EXPIRED", "high", em, rid,
                             f"import older than {int(restore_days)} days; HubSpot native restore unavailable",
                             window_expired=True)

    for em, rows in sorted(creates_by_email.items()):
        rids = sorted({r.get("record_id", "") for r in rows if r.get("record_id")})
        if len(rids) > 1:
            inc = add_incident("DUPLICATE_RECORD_CREATED", "high", em, ",".join(rids),
                               f"{len(rids)} records created for normalized email {em}")
            add_proposal("merge_duplicate_review", "high", em, ",".join(rids), "record_id",
                         "human_merge_review", ",".join(rids),
                         f"Duplicate CRM records created for {em}: {', '.join(rids)}", inc["incident_id"])

    for pr in bundle.plan_rows:
        rid_str = str(pr.get("row_id", ""))
        em = norm_email(pr.get("email"))
        if rid_str not in seen_plan_rows:
            inc = add_incident("APPROVED_ROW_NOT_IMPORTED", "medium", em, "",
                               f"approved row {rid_str} missing from job results")
            add_proposal("retry_failed_row_review", "medium", em, "", "row", "inspect_and_reimport", "missing",
                         f"Approved row {rid_str} ({em}) never appeared in job results", inc["incident_id"])

    return {
        "import_id": bundle.import_id,
        "source_mode": bundle.source_mode,
        "plan_sha256": bundle.plan_sha256,
        "approved": bundle.approved,
        "approved_by": bundle.approved_by,
        "planned_rows": len(bundle.plan_rows),
        "removed_rows": len(bundle.removed_rows),
        "job_rows_accepted": len(deduped_jobs),
        "replayed_idempotency_keys": len(replays),
        "replays": replays,
        "dead_letters": bundle.dead_letters,
        "incidents": incidents,
        "proposals": proposals,
        "review_items": review_items,
        "blockers": list(bundle.blockers) + extra_blockers,
        "input_hashes": dict(bundle.input_hashes),
        "reconciled_at": bundle.reconciled_at.strftime("%Y-%m-%dT%H:%M:%SZ") if bundle.reconciled_at else "",
    }


def baseline_count_check(bundle: BundleInput) -> dict[str, Any]:
    planned = len(bundle.plan_rows)
    applied = sum(1 for r in bundle.job_rows if r["status"] in {"created", "updated"})
    flag = planned != applied
    return {
        "incidents": ["COUNT_MISMATCH"] if flag else [],
        "proposals": [],
        "approval_blocked": False,
        "clobbered_oob_edits": 0,
    }


def baseline_naive_rollback(bundle: BundleInput, policy: dict[str, Any]) -> dict[str, Any]:
    tracked = list(policy.get("tracked_fields", []))
    pre_by_id = {r.get("record_id", ""): r for r in bundle.pre_crm if r.get("record_id")}
    post_by_id = {r.get("record_id", ""): r for r in bundle.post_crm if r.get("record_id")}
    incidents: list[str] = []
    proposals: list[str] = []
    clobbered_oob = 0
    history_fields = {(h.get("record_id", ""), h.get("field", "")) for h in bundle.history_rows
                      if (h.get("source") or "").lower() != "import"}
    for rid, post_r in post_by_id.items():
        pre_r = pre_by_id.get(rid)
        if not pre_r:
            continue
        for f in tracked:
            if (pre_r.get(f, "").strip()) != (post_r.get(f, "").strip()):
                incidents.append("FIELD_CHANGED")
                proposals.append("restore_field_value")
                if (rid, f) in history_fields:
                    clobbered_oob += 1
    by_em: dict[str, int] = defaultdict(int)
    for r in bundle.job_rows:
        if r["status"] in {"created", "updated"}:
            by_em[r["email"]] += 1
    for em, cnt in by_em.items():
        if cnt > 1:
            incidents.append("DUPLICATE_RECORD_CREATED")
            proposals.append("merge_duplicate_review")
    return {
        "incidents": sorted(set(incidents)),
        "proposals": sorted(set(proposals)),
        "approval_blocked": False,
        "clobbered_oob_edits": clobbered_oob,
    }
