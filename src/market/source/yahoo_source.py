"""Yahoo Finance (yfinance) — what the gateway does not serve yet.

Two things only: intraday bars for the stock page's 1-day chart (KR and US),
and US sector tags. The gateway keeps yahoo as a fallback of its own and asks
apps not to lean on it (the same server's trading app uses it, and its chart
address was rate-limited from this host on 2026-11-30); both go when the
gateway serves minute bars and US sectors.

A failed call raises SourceError (ops notes §11 소스 실패): an empty answer
would read as "no bars" or "no sector" and be shown or stored as such.
"""
from __future__ import annotations

from typing import List

import yfinance as yf  # type: ignore

from ...core.paths import split_symbol
from ...universe import search as uni_search
from .base import OHLCVBar, SourceError


def ticker(symbol_id: str) -> str:
    """'KR:005930' → '005930.KS' (KOSDAQ: '.KQ'); 'US:BRK/B' → 'BRK-B'."""
    market, code = split_symbol(symbol_id)
    if market == "KR":
        kosdaq = (uni_search.get(symbol_id) or {}).get("market") == "KOSDAQ"
        return f"{code}.KQ" if kosdaq else f"{code}.KS"
    return code.replace("/", "-").replace(".", "-")


def intraday(symbol_id: str, interval: str = "5m", period: str = "5d") -> List[OHLCVBar]:
    """Minute bars, ascending; [] when the range has none."""
    try:
        df = yf.Ticker(ticker(symbol_id)).history(period=period, interval=interval,
                                                  auto_adjust=False)
    except Exception as e:  # noqa: BLE001 — scrape-flaky, and that has to show
        raise SourceError(f"yahoo intraday {symbol_id}: {e}") from e
    if df is None or df.empty:
        return []
    return [OHLCVBar(ts=int(ts_pd.to_pydatetime().timestamp()),
                     open=float(row["Open"]), high=float(row["High"]),
                     low=float(row["Low"]), close=float(row["Close"]),
                     volume=float(row.get("Volume", 0) or 0))
            for ts_pd, row in df.iterrows()]


def sector(symbol_id: str) -> dict:
    """{sector, industry} of a US symbol (either None when yahoo has no tag:
    an ETF, a fresh listing). Raises SourceError when the call itself fails."""
    t = ticker(symbol_id)
    try:
        info = yf.Ticker(t).info or {}
    except Exception as e:  # noqa: BLE001 — network/parse: name it, do not hide it
        raise SourceError(f"yahoo info {t}: {str(e)[:120]}") from e
    return {"sector": info.get("sector") or None,
            "industry": info.get("industry") or None}
