"""A symbol's sector, for peer groups, the account page's grouping and the
analysis (fundamental_rules.md §E reads it for sector-relative norms).

KR comes from the gateway: the exchange's industry index (KOSPI) and the
standard industrial classification, refreshed weekly. US comes from the yahoo
tags the nightly fundamental job stores (store/sector_store.py), because the
gateway has no US sector yet.
"""
from __future__ import annotations

from typing import Optional

from ..core.paths import split_symbol
from .source import stockinfo_source
from .store import sector_store


def label(rec: Optional[dict]) -> Optional[str]:
    """A KR company's sector as one label: the exchange's industry index, or
    the standard industrial classification when it has none (most of KOSDAQ)."""
    if not rec:
        return None
    return (rec.get("sector") or "").strip() or (rec.get("industry") or "").strip() or None


def read(symbol_id: str) -> dict:
    """{sector, industry}, either None when unknown."""
    if split_symbol(symbol_id)[0] == "KR":
        rec = stockinfo_source.client().kr_sector(symbol_id)
        return {"sector": label(rec), "industry": (rec or {}).get("industry") or None}
    rec = sector_store.read(symbol_id) or {}
    return {"sector": rec.get("sector"), "industry": rec.get("industry")}


def kr_labels() -> dict:
    """{code: label} for every KR company the gateway has a sector for."""
    return {r["code"]: label(r) for r in stockinfo_source.client().kr_sectors()}
