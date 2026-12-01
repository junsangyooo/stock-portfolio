"""A symbol's sector, for peer groups, the account page's grouping and the
analysis (fundamental_rules.md §E reads it for sector-relative norms).

All from the gateway. KR: the exchange's industry index (KOSPI), or the
standard industrial classification where a company has none, refreshed
weekly. US: the broker's industry (Korean, one level — NVDA '반도체 및
반도체장비'), which the gateway is filling in for every listed symbol (the
registered ones first, then weekly); an ETF has none.
"""
from __future__ import annotations

from typing import Optional

from ..core.paths import split_symbol
from .source import stockinfo_source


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
    industry = (stockinfo_source.client().us_security(symbol_id) or {}).get("industry") or None
    return {"sector": industry, "industry": industry}


def kr_labels() -> dict:
    """{code: label} for every KR company the gateway has a sector for."""
    return {r["code"]: label(r) for r in stockinfo_source.client().kr_sectors()}
