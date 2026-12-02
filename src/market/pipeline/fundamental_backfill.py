"""KR statements (L2) for one symbol — the part of the fundamentals the
gateway does not serve in full yet (its disclosure collector has the six main
accounts and is still filling the detailed ones: cash flow, current items).

DART full statements, fetched only when the gateway's disclosure list shows a
periodic report (사업 · 반기 · 분기보고서, corrections included) received after
the newest one stored — a held company files four times a year, and asking
DART for five years of reports every morning spent ~700 calls a day of the
key the gateway's collector also uses.

US statements and all valuation are not collected: they are read when asked
(market/statements.py, market/valuation.py).
Idempotent: the store upserts on period, so a re-fetch overwrites
(restatements land that way).
"""
from __future__ import annotations

import sys
from datetime import date, timedelta
from typing import List

from .. import fundamental_metrics
from ..source import stockinfo_source
from ..store import financials_store
from ...core.paths import split_symbol

_PERIODIC = ("사업보고서", "반기보고서", "분기보고서")

_dart = None  # built on the first KR symbol


def _dart_source():
    global _dart
    if _dart is None:
        from ..source.dart_source import DartSource
        _dart = DartSource()
    return _dart


def new_periodic_report(symbol_id: str) -> bool:
    """True when this KR symbol has no statements stored, or the gateway has
    seen a periodic report received after the newest one stored."""
    filed = financials_store.latest_filed_at([symbol_id]).get(symbol_id)
    if not filed:
        return True
    after = (date.fromisoformat(filed[:10]) + timedelta(days=1)).isoformat()
    return any(any(k in (f.get("report_nm") or "") for k in _PERIODIC)
               for f in stockinfo_source.client().filings(symbol_id, start=after))


def financials(symbol_id: str, years: int = 4) -> int:
    """New periods written (0 when nothing new was filed)."""
    if not new_periodic_report(symbol_id):
        return 0
    # A DART failure raises (dart_source.DartError) and the job records the
    # symbol as failed; it must not become "no statements".
    rows = _dart_source().get_financials(symbol_id, years=years)
    return financials_store.write(symbol_id, rows)


def sanity_check(symbol_id: str) -> List[str]:
    """Anomaly flags for the latest stored period's derived metrics — catches
    implausible L2 inputs (mis-parsed filings) at collection time. Logged as
    warnings by fill_one, never a failure."""
    rows = financials_store.rows_as_dicts(symbol_id)
    if not rows:
        return []
    latest = rows[-1]
    prior = fundamental_metrics.find_prior_year(rows, latest.get("period", ""))
    derived = fundamental_metrics.compute(latest, prior_year=prior)
    quality = {
        "qoe": fundamental_metrics.quality_of_earnings(
            latest.get("operating_cf"), latest.get("net_income")),
        "sloan_accrual": fundamental_metrics.sloan_accrual(
            latest.get("net_income"), latest.get("operating_cf"),
            latest.get("investing_cf"), latest.get("total_assets")),
    }
    return [f"{latest.get('period')} {f}"
            for f in fundamental_metrics.anomaly_flags(derived, quality)]


def fill_one(symbol_id: str, years: int = 4) -> dict:
    """Statements for one KR symbol. ETFs have none (market/etf.py covers
    them), and a US symbol's are the gateway's."""
    from ...universe import search as uni_search
    if split_symbol(symbol_id)[0] != "KR":
        return {"symbol_id": symbol_id, "financials_rows": 0, "skipped": "gateway"}
    if uni_search.is_etf(symbol_id):
        return {"symbol_id": symbol_id, "financials_rows": 0, "skipped": "etf"}
    out = {"symbol_id": symbol_id, "financials_rows": financials(symbol_id, years=years)}
    flags = sanity_check(symbol_id)
    if flags:
        for flag in flags:
            print(f"[anomaly] {symbol_id} {flag}", file=sys.stderr)
        out["anomalies"] = flags
    return out
