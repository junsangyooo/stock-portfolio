"""The stock-information gateway — the one door to market facts.

Every app on the server gets stock data from one gateway (stock-information,
`/home/ubuntu/stock-information/app`). It owns the outside sources — KRX,
DART, the broker, SEC, FX — with their accounts, keys and rate limits, and
keeps what it collects in its own files. An app reads those files read-only
through the gateway's client, and asks the gateway's address only for what is
not stored yet (live quotes, a US symbol seen for the first time, the US
conditional screen).

This module is the only place that imports the client, so the rest of the
app never learns where it lives. Nothing here calls an outside source.

Not served by the gateway yet, and still fetched by this app (each named in
its own module): full KR statements (net income, cash flow, current items —
`source/dart_source.py`), US statements (`source/edgar_source.py`), intraday
bars and US sector tags (`source/yahoo.py`).
"""
from __future__ import annotations

import os
import sys
import threading

APP = "portfolio"
# What the gateway's KR market codes mean, in the names this app shows.
KR_MARKET = {"STK": "KOSPI", "KSQ": "KOSDAQ", "KNX": "KONEX", "ETF": "ETF", "ETN": "ETN"}
# The gateway's code folder; its client reads the gateway's data folder next to it.
HOME = os.environ.get("STOCKINFO_APP", "/home/ubuntu/stock-information/app")

_lock = threading.Lock()
_client = None


def client():
    """The shared client (`stockinfo.client.Client`). Built once per process."""
    global _client
    with _lock:
        if _client is None:
            if HOME not in sys.path:
                sys.path.insert(0, HOME)
            from stockinfo.client import Client  # type: ignore
            _client = Client(app=APP)
        return _client


def dart_corp(symbol_id: str) -> dict | None:
    """{symbol, corp_code, name} of a KR listed company, from the disclosure
    collector's company table (a gateway read path; no request)."""
    paths = client().paths                # puts the gateway on sys.path first
    from stockinfo.read import dart  # type: ignore  # the gateway's read path, shared by design
    return dart.corp(paths, symbol_id)
