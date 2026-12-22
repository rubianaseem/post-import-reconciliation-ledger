"""Runs dev, locked held-out, and adversarial evals against count_check and naive_rollback baselines.

Verifies evals/cases_v1_heldout.sha256 BEFORE scoring held-out.
All records are synthetic and author-labelled (consistency with written policy, not business value).
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from pir import ROOT
from pir.ingest import load_standalone
from pir.reconcile import baseline_count_check, baseline_naive_rollback, reconcile
from pir.util import read_json, write_json

CASES = ROOT / "evals" / "cases_v1"
LOCK = ROOT / "evals" / "cases_v1_heldout.sha256"


def verify_lock() -> tuple[bool, int, str]:
    lines = [ln.strip() for ln in LOCK.read_text(encoding="utf-8").splitlines() if ln.strip()]
    for ln in lines:
        expected, rel = ln.split("  ", 1)
        p = ROOT / rel
        if not p.exists():
            return False, 0, f"missing locked file: {rel}"
        actual = hashlib.sha256(p.read_bytes()).hexdigest()
        if actual != expected:
            return False, 0, f"hash mismatch in locked held-out file: {rel}"
    return True, len(lines), "ok"


def score_split(split: str, policy: dict) -> dict:
    split_dir = CASES / split
    cases = sorted(p for p in split_dir.iterdir() if p.is_dir())
    exact = 0
    block_exact = 0
    dead_exact = 0
    replay_exact = 0
    total_review_items = 0

    # Key operational safety counters
    silent_corruption_codes = {"OPT_OUT_REGRESSION", "LIFECYCLE_STAGE_REGRESSION", "UNEXPECTED_FIELD_OVERWRITE", "BLANK_OVERWROTE_VALUE", "SECONDARY_EMAIL_OVERWRITE"}
    integrity_codes = {"PLAN_HASH_MISMATCH", "UNAPPROVED_IMPORT_RUN", "IMPORT_BEFORE_APPROVAL", "IMPORT_AFTER_APPROVAL_EXPIRY", "REMOVED_ROW_IMPORTED", "UNPLANNED_RECORD_TOUCHED"}

    silent_cases = 0
    silent_missed_ledger = 0
    silent_missed_count = 0
    integrity_cases = 0
    integrity_missed_ledger = 0
    integrity_missed_count = 0
    integrity_missed_naive = 0
    oob_clobbered_ledger = 0
    oob_clobbered_naive = 0
    stale_or_bad_plan_cases = 0
    stale_accepted_ledger = 0
    stale_accepted_baselines = 0
    false_dupes_ledger = 0
    false_dupes_naive = 0
    mismatches = []

    for cdir in cases:
        gold = read_json(cdir / "gold.json")
        bundle = load_standalone(cdir, policy)
        pkt = reconcile(bundle, policy)
        cc = baseline_count_check(bundle)
        nr = baseline_naive_rollback(bundle, policy)

        got_inc = sorted(set(i["code"] for i in pkt["incidents"]))
        got_prop = sorted(set(p["action"] for p in pkt["proposals"]))
        got_blocked = len(pkt["blockers"]) > 0
        exp_inc = gold["expected_incidents"]
        exp_prop = gold["expected_proposals"]
        exp_blocked = gold["approval_should_block"]

        ok_inc = got_inc == exp_inc
        ok_prop = got_prop == exp_prop
        ok_blk = got_blocked == exp_blocked
        ok_dl = len(pkt["dead_letters"]) == gold.get("expect_dead_letters", 0)
        ok_rp = pkt["replayed_idempotency_keys"] == gold.get("expect_replays", 0)

        if ok_inc and ok_prop:
            exact += 1
        else:
            mismatches.append({
                "case": cdir.name,
                "exp_inc": exp_inc, "got_inc": got_inc,
                "exp_prop": exp_prop, "got_prop": got_prop,
            })
        if ok_blk:
            block_exact += 1
        if ok_dl:
            dead_exact += 1
        if ok_rp:
            replay_exact += 1
        total_review_items += len(pkt["review_items"])

        if any(c in silent_corruption_codes for c in exp_inc):
            silent_cases += 1
            if not any(c in silent_corruption_codes for c in got_inc):
                silent_missed_ledger += 1
            if not cc["incidents"]:
                silent_missed_count += 1

        if any(c in integrity_codes for c in exp_inc):
            integrity_cases += 1
            if not any(c in integrity_codes for c in got_inc):
                integrity_missed_ledger += 1
            if not cc["incidents"]:
                integrity_missed_count += 1
            if not any(c in integrity_codes for c in nr["incidents"]):
                integrity_missed_naive += 1

        if "OUT_OF_BAND_EDIT_CONFLICT" in exp_inc:
            # Ledger clobbers only if it proposes restore_field_value on an OOB-edited field
            oob_fields = {i["field"] for i in pkt["incidents"] if i["code"] == "OUT_OF_BAND_EDIT_CONFLICT"}
            for p in pkt["proposals"]:
                if p["action"] in {"restore_field_value", "export_reimport_remediation"} and p["field"] in oob_fields:
                    oob_clobbered_ledger += 1
            oob_clobbered_naive += nr["clobbered_oob_edits"]

        if exp_blocked:
            stale_or_bad_plan_cases += 1
            if not got_blocked:
                stale_accepted_ledger += 1
            stale_accepted_baselines += 1

        if "DUPLICATE_RECORD_CREATED" not in exp_inc and gold.get("expect_replays", 0) > 0:
            if "DUPLICATE_RECORD_CREATED" in got_inc:
                false_dupes_ledger += 1
            if "DUPLICATE_RECORD_CREATED" in nr["incidents"]:
                false_dupes_naive += 1

    return {
        "split": split,
        "cases": len(cases),
        "exact_case_matches": exact,
        "blocker_exact": block_exact,
        "dead_letter_exact": dead_exact,
        "replay_exact": replay_exact,
        "review_items": total_review_items,
        "silent_cases": silent_cases,
        "silent_missed_ledger": silent_missed_ledger,
        "silent_missed_count": silent_missed_count,
        "integrity_cases": integrity_cases,
        "integrity_missed_ledger": integrity_missed_ledger,
        "integrity_missed_count": integrity_missed_count,
        "integrity_missed_naive": integrity_missed_naive,
        "oob_clobbered_ledger": oob_clobbered_ledger,
        "oob_clobbered_naive": oob_clobbered_naive,
        "stale_or_bad_plan_cases": stale_or_bad_plan_cases,
        "stale_accepted_ledger": stale_accepted_ledger,
        "stale_accepted_baselines": stale_accepted_baselines,
        "false_dupes_on_replay_ledger": false_dupes_ledger,
        "false_dupes_on_replay_naive": false_dupes_naive,
        "mismatches": mismatches,
    }


def main() -> int:
    ok, nfiles, msg = verify_lock()
    if not ok:
        print(f"LOCK CHECK FAILED: {msg}")
        return 2
    print(f"held-out lock verified: {nfiles} files OK")
    policy = read_json(ROOT / "config" / "policy.json")
    results = {}
    for sp in ("dev", "heldout", "adversarial"):
        r = score_split(sp, policy)
        results[sp] = r
        print(
            f"{sp}: exact {r['exact_case_matches']}/{r['cases']} | blockers {r['blocker_exact']}/{r['cases']} | "
            f"silent missed {r['silent_missed_ledger']}/{r['silent_cases']} (count_check {r['silent_missed_count']}/{r['silent_cases']}) | "
            f"integrity missed {r['integrity_missed_ledger']}/{r['integrity_cases']} (count_check {r['integrity_missed_count']}, naive {r['integrity_missed_naive']}) | "
            f"OOB clobbered {r['oob_clobbered_ledger']} vs naive {r['oob_clobbered_naive']} | "
            f"stale/bad accepted {r['stale_accepted_ledger']}/{r['stale_or_bad_plan_cases']} (baselines {r['stale_accepted_baselines']}) | "
            f"replay false dupes {r['false_dupes_on_replay_ledger']} vs naive {r['false_dupes_on_replay_naive']} | "
            f"review items {r['review_items']}"
        )
        if r["mismatches"]:
            for m in r["mismatches"]:
                print(f"  MISMATCH {m}")

    write_json(ROOT / "evals" / "results.json", {"lock_files": nfiles, "splits": results})
    return 0 if all(results[s]["exact_case_matches"] == results[s]["cases"] and results[s]["blocker_exact"] == results[s]["cases"] for s in ("dev", "heldout", "adversarial")) else 1


if __name__ == "__main__":
    raise SystemExit(main())
