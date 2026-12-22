"""Deterministic helpers: hashing, timestamps, normalization, CSV I/O and formula escaping."""
from __future__ import annotations

import csv
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

UNICODE_SPACES = re.compile(r"[\s\u00a0\u200b\u200c\u200d\ufeff]+")
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_obj(obj: Any) -> str:
    return sha256_bytes(canonical_json(obj).encode("utf-8"))


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=True) + "\n", encoding="utf-8")


def norm_email(raw: str | None) -> str:
    if not raw:
        return ""
    return UNICODE_SPACES.sub("", raw.strip()).lower()


def norm_bool(raw: str | None, true_vals: set[str]) -> bool:
    if raw is None:
        return False
    return raw.strip().lower() in true_vals


def parse_dt(raw: str | None) -> datetime | None:
    if not raw:
        return None
    s = raw.strip()
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    if " " in s and "T" not in s:
        s = s.replace(" ", "T", 1)
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def iso_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_csv_rows(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        out: list[dict[str, str]] = []
        for row in reader:
            out.append({(k or "").strip(): (v if v is not None else "").strip() for k, v in row.items()})
        return out


def escape_csv_cell(value: Any) -> str:
    s = "" if value is None else str(value)
    if s and s[0] in FORMULA_PREFIXES:
        return "'" + s
    return s


def write_csv_safe(path: Path, fieldnames: list[str], rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        for r in rows:
            w.writerow({k: escape_csv_cell(r.get(k, "")) for k in fieldnames})


def safe_resolve_within(base: Path, name: str) -> Path:
    base_r = base.resolve()
    target = (base_r / name).resolve()
    if base_r not in target.parents and target != base_r:
        raise ValueError(f"path escapes base directory: {name}")
    return target
