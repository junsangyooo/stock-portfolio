"""Valuation — PER, PBR, PSR, EPS, BPS, DPS, dividend yield, market cap.

KR is the gateway's: market cap is the exchange's figure for the day, and the
statements are the ones known by that day (one formula for every app on the
server). PER and EPS stay empty until the disclosure collector carries net
income; PBR, PSR and the dividend yield are there now.

US is computed here, because the gateway has no US statements yet: the EDGAR
rows this app stores (store/financials_store.py) against the gateway's closes.
One latest annual EPS (else the latest quarter × 4) and one book value per
share are applied across the close series, so PER/PBR move with the price.
Replace it with the gateway's when it carries US statements.

Nothing is stored: a latest value is one read, and the US history is a few
hundred closes against twenty statement rows.
"""
from __future__ import annotations

from typing import Optional, Sequence

from ..core import kst
from ..core.paths import split_symbol
from . import bars
from .source import stockinfo_source
from .store import financials_store

# A valuation is there when one of these is: market cap alone values nothing.
RATIOS = ("per", "pbr", "psr", "div_yield")

Num = Optional[float]


def _kr(symbol_id: str) -> dict:
    v = stockinfo_source.client().kr_valuation(symbol_id, kst.today())
    if not v:
        return {}
    inputs = v.get("inputs") or {}
    mcap, close = v.get("mktcap"), v.get("close")
    shares = mcap / close if mcap and close else None
    ni, eq = inputs.get("net_income_ttm"), inputs.get("equity")
    out = {"per": v.get("per"), "pbr": v.get("pbr"), "psr": v.get("psr"),
           "eps": ni / shares if ni is not None and shares else None,
           "bps": eq / shares if eq is not None and shares else None,
           "dps": inputs.get("dps"), "div_yield": v.get("div_yield"), "market_cap": mcap}
    # a day with a bar but no statements to value it by is no valuation
    return {"date": v["date"], **out} if any(out[k] is not None for k in RATIOS) else {}


# ── US: statements × closes ────────────────────────────────────────────────
def _shares(rows: Sequence[dict]) -> Num:
    """net_income / EPS from the most recent period having both (eps != 0)."""
    for r in reversed(rows):
        ni, eps = r.get("net_income"), r.get("eps")
        if ni is not None and eps not in (None, 0):
            return ni / eps
    return None


def _annual_eps(rows: Sequence[dict]) -> Num:
    """Latest FY EPS; else the latest quarterly EPS × 4."""
    for r in reversed(rows):
        if str(r.get("period", "")).endswith("FY") and r.get("eps") not in (None, 0):
            return r["eps"]
    for r in reversed(rows):
        if r.get("eps") not in (None, 0):
            return r["eps"] * 4
    return None


def _latest_equity(rows: Sequence[dict]) -> Num:
    for r in reversed(rows):
        if r.get("total_equity") is not None:
            return r["total_equity"]
    return None


def build(rows: Sequence[dict], closes: Sequence[tuple]) -> list[dict]:
    """rows = statement dicts (oldest→newest); closes = [(date, close), …]."""
    if not rows or not closes:
        return []
    shares = _shares(rows)
    eps = _annual_eps(rows)
    equity = _latest_equity(rows)
    bps = equity / shares if equity is not None and shares else None
    if not (eps and eps > 0) and not (bps and bps > 0):
        return []                          # nothing to value the closes by
    return [{"date": day, "per": close / eps if eps and eps > 0 else None,
             "pbr": close / bps if bps and bps > 0 else None, "psr": None,
             "eps": eps, "bps": bps, "dps": None, "div_yield": None,
             "market_cap": close * shares if shares else None}
            for day, close in closes if close and close > 0]


def _us_series(symbol_id: str, days: int) -> list[dict]:
    rows = financials_store.rows_as_dicts(symbol_id)
    if not rows:
        return []
    closes = [(r["date"], r["close"]) for r in bars.rows(symbol_id, bars.start_for(days))]
    return build(rows, closes)


def latest(symbol_id: str) -> dict:
    """The newest valuation {date, per, pbr, …}, or {} when there is none."""
    if split_symbol(symbol_id)[0] == "KR":
        return _kr(symbol_id)
    series = _us_series(symbol_id, 14)
    return series[-1] if series else {}


def history(symbol_id: str) -> Optional[list[dict]]:
    """The daily series the own-history band ranks against; None when this
    app has none to give (KR: the gateway computes one day per call, and a
    series is not served yet)."""
    if split_symbol(symbol_id)[0] == "KR":
        return None
    return _us_series(symbol_id, bars.HISTORY_DAYS)
