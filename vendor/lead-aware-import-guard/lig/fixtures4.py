"""Local read-only fixture server for slice 4. SYNTHETIC DATA ONLY.

Slice 3's fixture answers every SOQL query from one list, so a `FROM Contact` query also returned Lead rows. This server
answers by object, like Salesforce does:
  /services/data/v59.0/query?q=SELECT ... FROM Contact     Salesforce Contact records
  /services/data/v59.0/query?q=SELECT ... FROM Lead        Salesforce Lead records
  /services/data/v59.0/query/<object>-<start>              next page (nextRecordsUrl keeps the object)
Slice 3's endpoints are served unchanged in shape: properties, list memberships, contact index, Contact describe.
Dependency endpoints (mock, read-only):
  /automation/v4/flows?after=&limit=          workflow summaries (paged), shaped like HubSpot's Workflows v4 list
  /automation/v4/flows/{id}                  one workflow with the contact properties it references
  /crm/v3/lists/{id}?includeFilters=true      one list with its filter definition (properties it filters on)
  /mock/v1/lists                             list ids. HubSpot's list search is a POST, and this connector is GET-only, so
                                             the inventory is a mock stand-in.
  /mock/v1/reports                           a report inventory. HubSpot has no public reports API that I could verify, so
                                             this endpoint is a mock of an exported inventory, not a documented API.
Anything other than GET is 405. Scripts per endpoint inject 429, 5xx, 403, bad JSON, stale Date, drift and truncation.
"""
from __future__ import annotations

import json
import re
import threading
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from rig import fixtures as F3  # vendored slice 3 fixture helpers (unchanged)

FMT = "%Y-%m-%dT%H:%M:%SZ"
SOQL = "/services/data/v59.0/query"


class World:
    def __init__(self, now: datetime, properties: list[dict], *, sf_contacts: list[dict], sf_leads: list[dict],
                 hs_contacts: list[dict], memberships: list[dict], workflows: list[dict], lists: list[dict],
                 reports: list[dict], page_size: int = 3, dep_page: int = 3):
        self.now = now
        self.properties = properties
        self.sf_contacts, self.sf_leads = sf_contacts, sf_leads
        self.hs_contacts, self.memberships = hs_contacts, memberships
        self.workflows, self.lists, self.reports = workflows, lists, reports
        self.page_size, self.dep_page = page_size, dep_page
        self.script: dict[str, list[dict]] = {}
        self.flags: dict[str, dict] = {}   # persistent per-endpoint behaviour, e.g. {"sf_lead": {"drift": True}}
        self.requests: list[str] = []
        self.sf_last_modified = now - timedelta(days=3)
        self.lock = threading.Lock()

    def next_step(self, ep: str) -> dict:
        with self.lock:
            steps = self.script.get(ep, [])
            step = dict(steps.pop(0)) if steps else {}
        step.update({k: v for k, v in self.flags.get(ep, {}).items() if k not in step})
        return step


class _H(BaseHTTPRequestHandler):
    server_version = "fixture4/1"

    def log_message(self, *a):
        pass

    def date_time_string(self, timestamp=None):
        return getattr(self, "_fixture_date", None) or super().date_time_string(timestamp)

    def _send(self, status, body=None, headers=None, raw=None):
        headers = dict(headers or {})
        self._fixture_date = headers.pop("Date", None)
        self.send_response(status)
        for k, v in headers.items():
            self.send_header(k, v)
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else b"")
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        self._send(405, {"error": "read-only fixture"})

    do_PUT = do_PATCH = do_DELETE = do_POST

    def do_GET(self):
        w: World = self.server.world
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        w.requests.append(u.path + ("?" + u.query if u.query else ""))
        p = u.path
        obj = None
        if p == F3.OBJ_PROPS:
            ep = "hs_properties"
        elif p.startswith("/crm/v3/lists/") and p.endswith("/memberships"):
            ep = "hs_memberships"
        elif p == "/crm/v3/objects/contacts":
            ep = "hs_contacts"
        elif p == F3.DESCRIBE:
            ep = "sf_describe"
        elif p.startswith(SOQL + "/"):
            obj, _ = p[len(SOQL) + 1:].rsplit("-", 1)
            ep = "sf_" + obj.lower()
        elif p == SOQL:
            obj = "Lead" if re.search(r"\bFROM\s+Lead\b", q.get("q", ""), re.I) else "Contact"
            ep = "sf_" + obj.lower()
        elif p == "/automation/v4/flows":
            ep = "dep_flows"
        elif p.startswith("/automation/v4/flows/"):
            ep = "dep_flow"
        elif re.fullmatch(r"/crm/v3/lists/[^/]+", p):
            ep = "dep_list"
        elif p == "/mock/v1/reports":
            ep = "dep_reports"
        elif p == "/mock/v1/lists":
            ep = "dep_lists"
        else:
            return self._send(404, {"error": "not found"})
        step = w.next_step(ep)
        # data faults describe the whole read, not one page: remember them for the following pages of this read
        sticky = getattr(w, "sticky", None)
        if sticky is None:
            sticky = w.sticky = {}
        if any(k in step for k in ("future", "truncated", "drop_optout")) or (ep, "start") in sticky:
            if p == SOQL or not p.startswith(SOQL + "/"):
                sticky[(ep, "start")] = {k: step[k] for k in ("future", "truncated", "drop_optout") if k in step}
            for k, v in sticky.get((ep, "start"), {}).items():
                step.setdefault(k, v)
        date = w.now + timedelta(minutes=step.get("date_min", 0))
        hdr = {"Date": format_datetime(date.astimezone(timezone.utc), usegmt=True)}
        st = step.get("status", 200)
        if st == 429:
            return self._send(429, {"status": "error"}, dict(hdr, **{"Retry-After": str(step.get("retry_after", 1))}))
        if st >= 400:
            return self._send(st, {"status": "error"}, hdr)
        if step.get("body") == "bad_json":
            return self._send(200, raw=b'{"records": [{"Id": "003', headers=hdr)
        if ep == "hs_properties":
            res = [F3.hs_property(x, i, "2026-11-02T09:00:00Z") for i, x in enumerate(w.properties)]
            return self._send(200, {"results": res}, hdr)
        if ep == "sf_describe":
            hdr["Last-Modified"] = format_datetime(w.sf_last_modified.astimezone(timezone.utc), usegmt=True)
            return self._send(200, F3.sf_describe(w.sf_last_modified), hdr)
        if ep in ("sf_lead", "sf_contact", "hs_memberships", "hs_contacts"):
            return self._paged(w, ep, obj, q, p, step, hdr, date)
        return self._deps(w, ep, p, q, step, hdr)

    def _paged(self, w, ep, obj, q, p, step, hdr, date):
        if ep == "sf_lead":
            data, ts = w.sf_leads, "SystemModstamp"
        elif ep == "sf_contact":
            data, ts = w.sf_contacts, "SystemModstamp"
        elif ep == "hs_memberships":
            data, ts = w.memberships, "membershipTimestamp"
        else:
            data, ts = w.hs_contacts, "updatedAt"
        sf = ep.startswith("sf_")
        start = int(p.rsplit("-", 1)[1]) if (sf and p.startswith(SOQL + "/")) else int(q.get("after", 0) or 0)
        page_no = start // w.page_size + 1
        if step.get("throttle_page") == page_no:
            return self._send(429, {"status": "error"}, dict(hdr, **{"Retry-After": "1"}))
        chunk = [dict(r) for r in data[start:start + w.page_size]]
        if step.get("drop_optout"):
            for r in chunk:
                r.pop("HasOptedOutOfEmail", None)
        if page_no == 2 and chunk and step.get("drift"):
            chunk[0][ts] = (date + timedelta(seconds=30)).strftime(FMT)
        if page_no == 2 and chunk and step.get("future"):
            chunk[0][ts] = (date + timedelta(hours=3)).strftime(FMT)
        nxt = start + w.page_size
        total = len(data) + (1 if step.get("truncated") else 0)
        if sf:
            body = {"totalSize": total, "done": nxt >= len(data), "records": chunk}
            if nxt < len(data):
                body["nextRecordsUrl"] = f"{SOQL}/{obj}-{nxt}"
        else:
            body = {"results": chunk, "total": total}
            if nxt < len(data):
                body["paging"] = {"next": {"after": str(nxt)}}
        return self._send(200, body, hdr)

    def _deps(self, w, ep, p, q, step, hdr):
        if ep == "dep_flows":
            after = int(q.get("after", 0) or 0)
            limit = int(q.get("limit", w.dep_page) or w.dep_page)
            chunk = [{"id": f["id"], "name": f["name"], "isEnabled": f.get("isEnabled", True), "flowType": "WORKFLOW",
                      "objectTypeId": "0-1", "updatedAt": "2026-12-01T09:00:00Z"} for f in w.workflows[after:after + limit]]
            if step.get("truncated"):
                chunk = chunk[:-1] if chunk else chunk
            body = {"results": chunk}
            if after + limit < len(w.workflows):
                body["paging"] = {"next": {"after": str(after + limit)}}
            body["total"] = len(w.workflows) + (1 if step.get("truncated") else 0)
            return self._send(200, body, hdr)
        if ep == "dep_flow":
            fid = p.rsplit("/", 1)[1]
            f = next((x for x in w.workflows if x["id"] == fid), None)
            if f is None:
                return self._send(404, {"error": "not found"}, hdr)
            filters = [{"filterType": "PROPERTY", "property": r["property"],
                        "operation": {"operationType": "ENUMERATION", "operator": "IS_ANY_OF", "values": r.get("values") or []}}
                       for r in f["references"]]
            return self._send(200, {"id": f["id"], "name": f["name"], "isEnabled": f.get("isEnabled", True),
                                    "enrollmentCriteria": {"type": "LIST_BASED", "listFilterBranch": {
                                        "filterBranchType": "OR", "filterBranches": [
                                            {"filterBranchType": "AND", "filters": filters, "filterBranches": []}], "filters": []}},
                                    "actions": [], "updatedAt": "2026-12-01T09:00:00Z"}, hdr)
        if ep == "dep_list":
            lid = p.rsplit("/", 1)[1]
            l = next((x for x in w.lists if x["id"] == lid), None)
            if l is None:
                return self._send(404, {"error": "not found"}, hdr)
            out = {"list": {"listId": l["id"], "name": l["name"], "processingType": "DYNAMIC", "objectTypeId": "0-1",
                            "updatedAt": "2026-12-01T09:00:00Z"}}
            if q.get("includeFilters") == "true":
                out["list"]["filterBranch"] = {"filterBranchType": "OR", "filters": [], "filterBranches": [
                    {"filterBranchType": "AND", "filterBranches": [],
                     "filters": [{"filterType": "PROPERTY", "property": r["property"],
                                  "operation": {"operationType": "ENUMERATION", "values": r.get("values") or []}}
                                 for r in l["references"]]}]}
            return self._send(200, out, hdr)
        if ep == "dep_lists":
            return self._send(200, {"results": [{"listId": l["id"], "name": l["name"]} for l in w.lists]}, hdr)
        return self._send(200, {"results": [{"id": r["id"], "name": r["name"], "properties": [x["property"] for x in r["references"]],
                                             "updatedAt": "2026-12-01T09:00:00Z"} for r in w.reports]}, hdr)


class FixtureServer:
    def __init__(self, world: World):
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _H)
        self.httpd.world = world
        self.world = world
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()


def split_sf(records: list[dict], now: datetime) -> tuple[list[dict], list[dict]]:
    """Case records ({object, Email, HasOptedOutOfEmail, IsConverted}) -> Salesforce-shaped Contact and Lead lists."""
    contacts, leads = [], []
    for i, r in enumerate(records):
        stamp = r.get("SystemModstamp") or (now - timedelta(days=2)).strftime(FMT)
        if r.get("object") == "Lead":
            leads.append({"attributes": {"type": "Lead", "url": f"/services/data/v59.0/sobjects/Lead/00Q{i:04d}"}, "Id": f"00QFIX{i:04d}",
                          "Email": r["Email"], "HasOptedOutOfEmail": bool(r["HasOptedOutOfEmail"]),
                          "IsConverted": bool(r.get("IsConverted", False)), "SystemModstamp": stamp})
        else:
            contacts.append({"attributes": {"type": "Contact", "url": f"/services/data/v59.0/sobjects/Contact/003{i:04d}"},
                             "Id": f"003FIX{i:04d}", "Email": r["Email"], "HasOptedOutOfEmail": bool(r["HasOptedOutOfEmail"]),
                             "SystemModstamp": stamp})
    return contacts, leads
