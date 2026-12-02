"""A symbol's statements, one period per row, oldest first — what the
fundamental page, the analysis and US valuation read.

KR  DART full statements this app collects for the symbols it is given
    (pipeline/fundamental_backfill.py → store/financials_store.py): the
    gateway's disclosure collector has the six main accounts (net income
    among them) and is still filling the detailed ones (cash flow, current
    items).
US  the gateway's EDGAR facts, read when asked (no copy here): the
    three-month value of each quarter (the gateway derives Q4 and the
    cash-flow quarters from the cumulative ones), the annual report's own
    year values, and the balance sheet at each period end. The gateway holds
    them for every SEC filer and refreshes a company after its new 10-K or 10-Q.

A row is {period, fs_div, report_date, source, <financials_store.NUMERIC>}.
'YYYYQn' is the calendar quarter of the period end (a fiscal quarter ending
in late January is '…Q1') and 'YYYYFY' the year of the fiscal year's end, so
series compare across companies and markets.
"""
from __future__ import annotations

from collections import Counter
from datetime import date, timedelta
from typing import Iterable

from ..core.paths import split_symbol
from .source import stockinfo_source
from .store import financials_store

# the gateway's item → this app's field
_FLOW = {"revenue": "revenue", "gross_profit": "gross_profit",
         "operating_income": "operating_income", "net_income": "net_income",
         "eps_basic": "eps", "cfo": "operating_cf", "cfi": "investing_cf",
         "cff": "financing_cf"}
_INSTANT = {"assets": "total_assets", "liabilities": "total_liabilities",
            "equity": "total_equity", "current_assets": "current_assets",
            "current_liabilities": "current_liabilities"}
_PERIODIC = ("10-K", "10-Q", "20-F", "40-F")   # amendments ('10-K/A') included
_ANNUAL = ("10-K", "20-F", "40-F")
_YEARS = 6


def _quarter(end: str) -> str:
    return f"{end[:4]}Q{(int(end[5:7]) - 1) // 3 + 1}"


def _units(facts: list[dict]) -> dict[str, Counter]:
    out: dict[str, Counter] = {}
    for f in facts:
        out.setdefault(f["item"], Counter())[f["unit"]] += 1
    return out


def _us_rows(symbol_id: str) -> list[dict]:
    si = stockinfo_source.client()
    cut = (date.today() - timedelta(days=366 * _YEARS)).isoformat()
    cells: dict[str, dict] = {}       # period → {field: value}
    ends: dict[str, str] = {}         # period → its end date

    def put(period: str, end: str, field: str, value) -> None:
        if end >= cut:
            cells.setdefault(period, {})[field] = value
            ends.setdefault(period, end)

    for item, field in _FLOW.items():
        for q in si.us_quarterly(symbol_id, item):
            put(_quarter(q["end_date"]), q["end_date"], field, q["value"])
    # the year itself, as the annual report states it: the latest filing of
    # the highest-ranked concept in the item's usual unit, like the gateway
    # picks its quarters
    facts = [f for f in si.us_financials(symbol_id) if f["item"] in _FLOW]
    unit = {item: c.most_common(1)[0][0] for item, c in _units(facts).items()}
    best: dict[tuple, dict] = {}
    for f in facts:
        if f["unit"] != unit[f["item"]] or not f["start_date"] or not (f["form"] or "").startswith(_ANNUAL):
            continue
        if not 350 <= (date.fromisoformat(f["end_date"]) - date.fromisoformat(f["start_date"])).days <= 380:
            continue
        k = (f["item"], f["end_date"])
        if k not in best or (f["rank"], best[k]["filed"]) < (best[k]["rank"], f["filed"]):
            best[k] = f
    years = {}
    for (item, end), f in best.items():
        years[end] = f"{end[:4]}FY"
        put(years[end], end, _FLOW[item], f["value"])
    for item, field in _INSTANT.items():
        for q in si.us_quarterly(symbol_id, item):
            end = q["end_date"]
            put(_quarter(end), end, field, q["value"])
            if end in years:
                put(years[end], end, field, q["value"])

    out = []
    for period in sorted(cells, key=lambda p: (ends[p], p.endswith("FY"))):
        vals = cells[period]
        if "net_income" not in vals and "revenue" not in vals:
            continue                  # a period with stray balance-sheet values only
        row = {"period": period, "fs_div": "CFS", "report_date": ends[period], "source": "edgar"}
        out.append({**row, **{f: vals.get(f) for f in financials_store.NUMERIC}})
    return out


def rows(symbol_id: str) -> list[dict]:
    """Every stored or served period, oldest first; [] when there is none."""
    if split_symbol(symbol_id)[0] == "US":
        return _us_rows(symbol_id)
    return financials_store.rows_as_dicts(symbol_id)


def filed_at(symbol_ids: Iterable[str]) -> dict:
    """{symbol_id: the newest periodic filing behind its statements, YYYY-MM-DD}
    for those that have one — what tells "a report landed since we last looked"."""
    ids = list(dict.fromkeys(symbol_ids))
    out = financials_store.latest_filed_at([s for s in ids if split_symbol(s)[0] != "US"])
    si = stockinfo_source.client()
    for sid in ids:
        if split_symbol(sid)[0] == "US":
            known = [f["known_at"][:10] for f in si.us_financials(sid)
                     if (f["form"] or "").startswith(_PERIODIC) and f["known_at"]]
            if known:
                out[sid] = max(known)
    return out
