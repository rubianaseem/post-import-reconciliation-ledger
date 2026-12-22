"""Slice 4 read-only connectors: Salesforce Lead (slice 3 read Contact only) and workflow/list/report dependencies.

HTTP retries reuse slice 3's rig.connectors.Http unchanged: bounded attempts, 429 Retry-After with a cap, 5xx and
malformed JSON back off, other 4xx not retried. Verdicts, checked in this order:
  Salesforce Lead
    FETCH_FAILED        still failing after the retry budget
    FUTURE_TIMESTAMP    a record SystemModstamp later than the source's own Date plus skew
    STALE_SERVER_DATE   the first page's Date older than max_server_age_minutes
    SYNC_FIELD_MISSING  a record lacks Email or HasOptedOutOfEmail
    SNAPSHOT_DRIFT      a record changed after page 1; re-read up to max_passes, then refuse
    TRUNCATED_SUSPECT   fewer records than totalSize
    OK / OK_RESUMED     accepted
  Dependencies
    FETCH_FAILED, STALE_SERVER_DATE, TRUNCATED_SUSPECT (a workflow list shorter than its total, or a workflow or list
    detail that cannot be read), QUARANTINED_METADATA (instruction-shaped names are masked, not refused), OK
Crash resume: the Lead read writes a checkpoint after every page into the run folder; a later call resumes from it.
GET only. Nothing here writes to any CRM.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote

from rig.connectors import FetchFailed, Http, Result, _date, _iso, _stale  # vendored, unchanged
from ccp.untrusted import screen
from ccp.util import parse_dt

ACCEPTED = {"OK", "OK_RESUMED"}
LEAD_SOQL = "SELECT Id, Email, HasOptedOutOfEmail, IsConverted, SystemModstamp FROM Lead ORDER BY SystemModstamp"


class SimulatedCrash(Exception):
    pass


def salesforce_leads(base: str, policy: dict, now: datetime, checkpoint: Path, sleep=None, crash_after_page: int | None = None) -> Result:
    http = Http(base, policy, sleep or (lambda s: None))
    r = Result("sf_lead", "FETCH_FAILED")
    checkpoint = Path(checkpoint)
    checkpoint.parent.mkdir(parents=True, exist_ok=True)
    for p in range(1, policy["max_passes"] + 1):
        r.passes = p
        cp = json.loads(checkpoint.read_text()) if checkpoint.exists() else None
        records, first_server, nxt, total, resumed = [], None, None, None, False
        if cp:
            records, first_server, nxt, total, resumed = cp["records"], parse_dt(cp["first_server"]) if cp["first_server"] else None, cp["next"], cp["total"], True
            if first_server and now - first_server > timedelta(minutes=policy["resume_ttl_minutes"]):
                checkpoint.unlink(missing_ok=True)
                records, first_server, nxt, total, resumed = [], None, None, None, False
        pages = 0
        try:
            while True:
                if records and nxt is None:
                    break
                path = nxt if nxt is not None else "/services/data/v59.0/query?q=" + quote(LEAD_SOQL)
                _, hdrs, body = http.get(path)
                server = _date(hdrs)
                if first_server is None:
                    first_server = server
                if not isinstance(body, dict) or not isinstance(body.get("records"), list):
                    raise FetchFailed("page has no records list")
                for rec in body["records"]:
                    t = parse_dt(rec["SystemModstamp"]) if rec.get("SystemModstamp") else None
                    if t and server and t > server + timedelta(minutes=policy["clock_skew_minutes"]):
                        checkpoint.unlink(missing_ok=True)
                        r.verdict, r.detail = "FUTURE_TIMESTAMP", "a Lead SystemModstamp is after the source's own Date"
                        r.requests, r.sleeps = http.requests, http.sleeps
                        return r
                records += body["records"]
                total, nxt = body.get("totalSize"), body.get("nextRecordsUrl")
                pages += 1
                checkpoint.write_text(json.dumps({"records": records, "first_server": _iso(first_server) if first_server else "",
                                                  "next": nxt, "total": total}))
                if crash_after_page is not None and pages >= crash_after_page and nxt is not None:
                    raise SimulatedCrash(f"simulated crash after page {pages}")
                if nxt is None:
                    break
        except FetchFailed as exc:
            r.detail, r.requests, r.sleeps = str(exc), http.requests, http.sleeps
            return r
        r.requests, r.sleeps = http.requests, http.sleeps
        r.server_time = _iso(first_server) if first_server else ""
        checkpoint_keep = False
        drifted = [x for x in records if first_server and x.get("SystemModstamp") and parse_dt(x["SystemModstamp"]) > first_server]
        if drifted:
            checkpoint.unlink(missing_ok=True)
            r.verdict, r.detail = "SNAPSHOT_DRIFT", f"{len(drifted)} Lead(s) changed after page one was served (pass {p})"
            continue
        checkpoint.unlink(missing_ok=True)
        if _stale(first_server, now, policy):
            r.verdict, r.detail = "STALE_SERVER_DATE", "first page Date is too old"
            return r
        if any(("Email" not in x or "HasOptedOutOfEmail" not in x) for x in records):
            r.verdict, r.detail = "SYNC_FIELD_MISSING", "a Lead record lacks Email or HasOptedOutOfEmail"
            return r
        if total is not None and len(records) != total:
            r.verdict, r.detail = "TRUNCATED_SUSPECT", f"read {len(records)} Leads, source reported {total}"
            return r
        r.data = records
        r.resumed = resumed
        r.verdict = "OK_RESUMED" if resumed else "OK"
        r.detail = f"{len(records)} Leads"
        stamps = [parse_dt(x["SystemModstamp"]) for x in records if x.get("SystemModstamp")]
        r.watermark = _iso(max(stamps)) if stamps else ""
        return r
    r.requests, r.sleeps = http.requests, http.sleeps
    return r


def _props_in_filters(node, out: dict):
    if isinstance(node, dict):
        if node.get("filterType") == "PROPERTY" and node.get("property"):
            vals = (node.get("operation") or {}).get("values") or None
            out.setdefault(node["property"], set())
            if vals:
                out[node["property"]] |= set(vals)
        for v in node.values():
            _props_in_filters(v, out)
    elif isinstance(node, list):
        for v in node:
            _props_in_filters(v, out)


def _refs(found: dict) -> list[dict]:
    return [{"property": k, "values": sorted(v) if v else None} for k, v in sorted(found.items())]


def dependencies(base: str, policy: dict, now: datetime, reports_path: str, sleep=None) -> Result:
    """Read workflows (list + detail), lists (with filters) and the report inventory; return slice 1 dependency shape."""
    http = Http(base, policy, sleep or (lambda s: None))
    r = Result("dependencies", "FETCH_FAILED")
    deps, masked, servers = [], [], []
    try:
        flows, after, total = [], None, None
        while True:
            path = "/automation/v4/flows?limit=100" + (f"&after={quote(after)}" if after else "")
            _, hdrs, body = http.get(path)
            servers.append(_date(hdrs))
            if not isinstance(body, dict) or not isinstance(body.get("results"), list):
                raise FetchFailed("workflow list has no results")
            flows += body["results"]
            total = body.get("total", total)
            after = ((body.get("paging") or {}).get("next") or {}).get("after")
            if not after:
                break
        if total is not None and len(flows) != total:
            r.verdict, r.detail, r.requests = "TRUNCATED_SUSPECT", f"read {len(flows)} workflows, source reported {total}", http.requests
            return r
        for f in flows:
            _, hdrs, d = http.get(f"/automation/v4/flows/{quote(str(f['id']))}")
            servers.append(_date(hdrs))
            found: dict = {}
            _props_in_filters((d or {}).get("enrollmentCriteria"), found)
            _props_in_filters((d or {}).get("actions"), found)
            name = d.get("name", "")
            if screen(name):
                masked.append(f["id"])
                name = "[quarantined name]"
            deps.append({"id": f["id"], "type": "workflow", "name": name, "references": _refs(found)})
        _, hdrs, inv = http.get("/mock/v1/lists")
        servers.append(_date(hdrs))
        for lid in [x["listId"] for x in (inv or {}).get("results", [])]:
            _, hdrs, d = http.get(f"/crm/v3/lists/{quote(lid)}?includeFilters=true")
            servers.append(_date(hdrs))
            lst = (d or {}).get("list") or {}
            if "filterBranch" not in lst:
                r.verdict, r.detail, r.requests = "TRUNCATED_SUSPECT", f"list {lid} returned without its filter definition", http.requests
                return r
            found = {}
            _props_in_filters(lst["filterBranch"], found)
            name = lst.get("name", "")
            if screen(name):
                masked.append(lid)
                name = "[quarantined name]"
            deps.append({"id": lid, "type": "list", "name": name, "references": _refs(found)})
        _, hdrs, d = http.get(reports_path)
        servers.append(_date(hdrs))
        for rp in (d or {}).get("results", []):
            name = rp.get("name", "")
            if screen(name):
                masked.append(rp["id"])
                name = "[quarantined name]"
            deps.append({"id": rp["id"], "type": "report", "name": name,
                         "references": [{"property": x, "values": None} for x in rp.get("properties", [])]})
    except FetchFailed as exc:
        r.detail, r.requests, r.sleeps = str(exc), http.requests, http.sleeps
        return r
    r.requests, r.sleeps = http.requests, http.sleeps
    first = servers[0] if servers else None
    r.server_time = _iso(first) if first else ""
    if any(_stale(s, now, policy) for s in servers):
        r.verdict, r.detail = "STALE_SERVER_DATE", "a dependency response Date is too old or missing"
        return r
    r.data = sorted(deps, key=lambda d: d["id"])
    r.verdict = "OK"
    r.detail = f"{len(deps)} dependencies" + (f"; {len(masked)} name(s) quarantined" if masked else "")
    return r
