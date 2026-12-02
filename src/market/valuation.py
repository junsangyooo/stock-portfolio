"""Valuation — PER, PBR, PSR, EPS, BPS, DPS, dividend yield, market cap.

KR is what the exchange publishes (the gateway's copy of KRX's PER/PBR
screen, every evening after 18:30, kept from 2023-08 — held symbols only from
2026-08-13): per-share figures from the latest annual report against the
day's close. The exchange has no PSR, so that one is the gateway's own
(market cap ÷ the last four quarters' revenue known by that day). The gateway
keeps every value and marks what to doubt (`flags`); a PSR whose revenue lags
the company's latest report, or that has no recent report, is left out. The
gateway's own PBR is a different definition — the latest quarter's total
equity, where the exchange takes the owners' share at the last fiscal year
end (2026-11-30: 005930 1.82 vs 3.0) — and the exchange's is the one shown.

US is computed here from the gateway's EDGAR statements (market/statements.py)
against its closes: one latest annual EPS (else the latest quarter × 4) and
one book value per share applied across the close series, so PER/PBR move
with the price.

Nothing is stored: a latest value is one or two reads, and a history is three
years of daily rows.
"""
from __future__ import annotations

from typing import Optional, Sequence

from ..core.paths import split_symbol
from . import bars, statements
from .source import stockinfo_source

# A valuation is there when one of these is: market cap alone values nothing.
RATIOS = ("per", "pbr", "psr", "div_yield")
# The gateway's marks that make its PSR not the company's current one
_PSR_DOUBT = {"revenue_ttm_behind", "no_recent_reports"}
# A figure older than this is no latest value: the exchange's arrive every
# evening, so ten calendar days only ever pass over a long holiday. Between
# the health check's four days and this, it is shown with its date and the
# sources page counts it late.
_LATEST_DAYS = 10

Num = Optional[float]


def kr_psr(v: Optional[dict]) -> Num:
    """The PSR of one of the gateway's valuation rows, unless its flags doubt it."""
    if not v or _PSR_DOUBT & set(v.get("flags") or ()):
        return None
    return v.get("psr")


def _kr_series(symbol_id: str, days: int) -> list[dict]:
    out = []
    for r in stockinfo_source.client().kr_krx_valuation(symbol_id, start=bars.start_for(days)):
        v = {"date": r["date"], "per": r["per"], "pbr": r["pbr"], "psr": None, "eps": r["eps"],
             "bps": r["bps"], "dps": r["dps"], "div_yield": r["div_yield"], "market_cap": r["mktcap"]}
        if any(v[k] is not None for k in RATIOS):
            out.append(v)
    return out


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


def _us_series(symbol_id: str, days: int, rows: Optional[list[dict]] = None) -> list[dict]:
    rows = statements.rows(symbol_id) if rows is None else rows
    if not rows:
        return []
    closes = [(r["date"], r["close"]) for r in bars.rows(symbol_id, bars.start_for(days))]
    return build(rows, closes)


def _series(symbol_id: str, days: int, rows: Optional[list[dict]] = None) -> list[dict]:
    if split_symbol(symbol_id)[0] == "KR":
        return _kr_series(symbol_id, days)
    return _us_series(symbol_id, days, rows)


def history(symbol_id: str, rows: Optional[list[dict]] = None) -> list[dict]:
    """The daily series the own-history band ranks against, oldest first.
    `rows` passes the US statements (market/statements.py) a caller already read."""
    return _series(symbol_id, bars.HISTORY_DAYS, rows)


def latest(symbol_id: str, series: Optional[list[dict]] = None) -> dict:
    """The newest valuation {date, per, pbr, …}, or {} when there is none.
    `series` passes a history() the caller already read."""
    rows = series if series is not None else _series(symbol_id, _LATEST_DAYS)
    if not rows or rows[-1]["date"] < bars.start_for(_LATEST_DAYS):
        return {}
    v = dict(rows[-1])
    if split_symbol(symbol_id)[0] == "KR":
        v["psr"] = kr_psr(stockinfo_source.client().kr_valuation(symbol_id, v["date"]))
    return v
