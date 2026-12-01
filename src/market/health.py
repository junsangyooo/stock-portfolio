"""How fresh the market facts are, for a given list of symbols, and whether
the gateway is answering.

The sources dashboard asks "is each price/statement source still delivering?".
Every answer here is a count over the symbols it is handed (ops notes §4: the
caller supplies the list, this layer never asks who holds what), plus the
things that are not per symbol (the gateway, the KR factor table).

A bar is late when its date is more than BAR_LATE_DAYS calendar days behind
today: four days covers a weekend plus a holiday without flagging it.
"""
from __future__ import annotations

import time
from datetime import date
from typing import Iterable

from ..core import kst
from ..universe import search as uni_search
from . import bars, etf, screener, sector, statements, valuation
from .source import stockinfo_source
from .store import quote_store

BAR_LATE_DAYS = 4
QUOTE_LATE_S = BAR_LATE_DAYS * 86400


def _count(ages: list, late: float) -> dict:
    """ages: one entry per symbol, None when nothing is there."""
    have = [a for a in ages if a is not None]
    return {"n": len(ages), "missing": len(ages) - len(have),
            "late": sum(a > late for a in have),
            "oldest": max(have) if have else None}


def _days_since(day: str | None, today: date) -> int | None:
    if not day:
        return None
    return (today - date.fromisoformat(str(day)[:10])).days


def symbols(symbol_ids: Iterable[str]) -> dict:
    """Per fact, how many of these symbols have it and how many lag.
    Ages are in days (quotes in seconds)."""
    ids = list(dict.fromkeys(symbol_ids))
    today = kst.now().date()
    now = time.time()

    def bar_age(sid):
        got = bars.last(sid, 1, days=120)   # a feed stopped weeks ago is late, not missing
        return _days_since(got[-1]["date"], today) if got else None

    def quote_age(sid):
        q = quote_store.get(sid)
        return int(now - q.ts) if q else None

    etfs = {s: etf.facts(s) for s in ids if uni_search.is_etf(s)}
    stocks = [s for s in ids if s not in etfs]   # ETFs have no statements
    filed = statements.filed_at(stocks)
    return {
        "bars": _count([bar_age(s) for s in ids], BAR_LATE_DAYS),
        "quotes": _count([quote_age(s) for s in ids], QUOTE_LATE_S),
        "valuation": _count([_days_since(valuation.latest(s).get("date"), today) for s in stocks],
                            BAR_LATE_DAYS),
        "filings": {"n": len(stocks), "with_filed_at": len(filed),
                    "newest": max(filed.values()) if filed else None},
        "sector": _count([0 if sector.read(s)["sector"] else None for s in stocks], 0),
        "etf": _count([_days_since((f or {}).get("date"), today) for f in etfs.values()],
                      BAR_LATE_DAYS),
    }


def factor_table() -> dict:
    """The newest KR factor table, and how many days old it is."""
    day = screener.newest_day()
    return {"date": day, "age_days": _days_since(day, kst.now().date())}


def gateway_state() -> dict:
    """Whether the gateway answers, and the problems its own status lists
    (a source blocked, an approval about to expire) — they explain a stale
    number on this app's pages."""
    try:
        s = stockinfo_source.client().status()
    except Exception as e:  # noqa: BLE001 — the dashboard must still render
        return {"up": False, "problems": [f"창구 상태를 읽지 못함: {str(e)[:120]}"],
                "updated_at": None}
    return {"up": bool(s.get("gateway_up")), "problems": list(s.get("problems") or []),
            "updated_at": s.get("updated_at")}
