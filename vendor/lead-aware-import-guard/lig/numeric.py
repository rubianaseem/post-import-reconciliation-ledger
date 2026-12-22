"""Stricter numeric profile for columns mapped to number properties.

Slice 1's number fit (ccp/values.kind_fit) counts any value containing a digit as a number, so a revenue-band column
("GBP 1m-5m", "250k-500k") looked like a number column and stayed mapped to annual_revenue. Slice 3 recorded 3 such wrong
mappings on its held-out set. Here a value is a number only if it is a plain number (optional sign, thousands separators,
decimals), optionally wrapped by one currency symbol or ISO code, or followed by one percent sign. A column mapped to a
number property whose non-blank values are not mostly strict numbers is held (not imported), never re-mapped by guesswork.

This only ever tightens: it can turn a mapped column into a held one; it never maps a column that was not mapped.
"""
from __future__ import annotations

import re

CUR = r"(?:[£$€¥]|(?:USD|GBP|EUR|usd|gbp|eur))"
NUM = r"[-+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
STRICT = re.compile(rf"^\s*(?:{CUR}\s*)?{NUM}\s*%?\s*$|^\s*{NUM}\s*{CUR}\s*$")


def is_strict_number(v: str) -> bool:
    return bool(STRICT.match((v or "").strip()))


def strict_fit(values: list[str]) -> tuple[float, int]:
    vals = [v for v in values if v and v.strip()]
    if not vals:
        return 1.0, 0
    return sum(is_strict_number(v) for v in vals) / len(vals), len(vals)


def check(mapping: list[dict], columns: list[list[str]], snapshot_props: dict, min_fit: float, number_props: list[str]) -> list[dict]:
    """Return findings for mapped columns targeting a number property whose values are not mostly strict numbers."""
    out = []
    for d in mapping:
        tgt = d.get("target")
        if d.get("status") != "mapped" or not tgt:
            continue
        p = snapshot_props.get(tgt) or {}
        if p.get("type") != "number" and tgt not in number_props:
            continue
        fit, n = strict_fit(columns[d["index"]])
        if n and fit < min_fit:
            examples = [v for v in columns[d["index"]] if v and v.strip() and not is_strict_number(v)][:3]
            out.append({"index": d["index"], "header": d["header"], "target": tgt, "strict_fit": round(fit, 3),
                        "examples": examples})
    return out
