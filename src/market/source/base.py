"""Shapes shared by the outside sources this app still calls itself
(DART, EDGAR, yahoo — see source/stockinfo_source.py for why they remain).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


class SourceError(RuntimeError):
    """A source failed to answer — network, scrape, rate limit. Raised
    instead of returning [] or None: an empty answer reads as "nothing new"
    and a dead feed then looks like a quiet market (ops notes §11 소스 실패).
    Batch callers catch it per symbol and name the symbol in their summary."""


@dataclass
class OHLCVBar:
    ts: int               # unix seconds at bar OPEN
    open: float
    high: float
    low: float
    close: float
    volume: float


@dataclass
class FinancialRow:
    """L2 financial statement — one row per reporting period."""
    period: str                          # "2024Q3" | "2024FY"
    fs_div: str = "CFS"                  # CFS=consolidated, OFS=separate
    report_date: str = ""               # ISO date (period end / filing)
    source: str = ""                    # dart | edgar
    revenue: Optional[float] = None
    gross_profit: Optional[float] = None
    operating_income: Optional[float] = None
    net_income: Optional[float] = None
    eps: Optional[float] = None           # basic EPS as reported (기본주당이익)
    total_assets: Optional[float] = None
    total_liabilities: Optional[float] = None
    total_equity: Optional[float] = None
    current_assets: Optional[float] = None
    current_liabilities: Optional[float] = None
    operating_cf: Optional[float] = None
    investing_cf: Optional[float] = None
    financing_cf: Optional[float] = None
    filed_at: Optional[str] = None        # ISO date the filing was received
