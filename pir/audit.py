"""Append-only SHA-256 hash-chained audit trail."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .util import iso_utc, sha256_bytes

GENESIS = "0" * 64


def append_event(path: Path, event: str, payload: dict[str, Any], ts: datetime | None = None) -> dict[str, Any]:
    path.parent.mkdir(parents=True, exist_ok=True)
    prev = GENESIS
    seq = 1
    if path.exists():
        lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        if lines:
            last = json.loads(lines[-1])
            prev = last["hash"]
            seq = int(last["seq"]) + 1
    when = iso_utc(ts or datetime.now(timezone.utc))
    body = {"seq": seq, "ts": when, "event": event, "payload": payload, "prev_hash": prev}
    raw = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    entry = dict(body)
    entry["hash"] = sha256_bytes(raw)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, sort_keys=True, ensure_ascii=True) + "\n")
    return entry


def verify_chain(path: Path) -> tuple[bool, int, str]:
    if not path.exists():
        return False, 0, "audit file missing"
    lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    prev = GENESIS
    for idx, ln in enumerate(lines, start=1):
        try:
            entry = json.loads(ln)
        except json.JSONDecodeError as e:
            return False, idx - 1, f"invalid JSON at line {idx}: {e}"
        expected_hash = entry.get("hash", "")
        if entry.get("prev_hash") != prev:
            return False, idx - 1, f"broken prev_hash at line {idx}"
        if int(entry.get("seq", -1)) != idx:
            return False, idx - 1, f"sequence mismatch at line {idx}"
        body = {k: v for k, v in entry.items() if k != "hash"}
        raw = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
        actual = sha256_bytes(raw)
        if actual != expected_hash:
            return False, idx - 1, f"hash mismatch at line {idx}"
        prev = expected_hash
    return True, len(lines), "ok"
