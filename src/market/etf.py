"""ETF facts — NAV, premium, net assets and the 3-month return, read from the
gateway's daily ETF rows (the exchange's own figures), and the ETF's class
from the exchange's ETF list (underlying market · asset class, weekly).

The facts come from the newest official row. The evening row from the
exchange's web screen carries an estimated NAV and no net assets until the
official row replaces it the next morning (measured 2026-11-27: all 1,191 ETFs
at net assets 0), so a premium computed on it would be off.

The fundamental domain reads these for an ETF instead of statements, and the
stock page draws them as tiles.
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Optional

from . import bars
from .source import stockinfo_source


def facts(symbol_id: str) -> Optional[dict]:
    """{date, close, nav, premium_pct, return_3m_pct, aum_eokwon, value_eok,
    index_name, category, source} or None when the symbol is not an ETF or has
    no official row."""
    rows = bars.rows(symbol_id, bars.start_for(130))
    if not rows or rows[-1].get("kind") != "etf":
        return None
    official = [r for r in rows if r.get("netasset")]
    if not official:
        return None
    r = official[-1]
    close, nav = r.get("close"), r.get("nav")
    cut = (date.fromisoformat(r["date"]) - timedelta(days=91)).isoformat()
    base = [x["close"] for x in rows if x["date"] <= cut and x.get("close")]
    info = stockinfo_source.client().kr_etf_info(symbol_id) or {}
    return {
        "date": r["date"],
        "close": close,
        "nav": nav,
        # 괴리율: (price − NAV) / NAV, + premium / − discount
        "premium_pct": round((close - nav) / nav * 100, 3) if close and nav else None,
        # adjusted closes, so a distribution is not read as a fall
        "return_3m_pct": round((close / base[-1] - 1) * 100, 2) if close and base else None,
        "aum_eokwon": round(r["netasset"] / 1e8, 1),          # 순자산총액, 억원
        "value_eok": round(r["value"] / 1e8, 1) if r.get("value") is not None else None,  # 거래대금
        "index_name": r.get("index_name"),                    # 기초지수
        # 분류: '해외 · 주식', '국내 · 채권' …
        "category": " · ".join(x for x in (info.get("base_market"), info.get("asset_class")) if x) or None,
        "source": r.get("src"),
    }
