"""An in-memory stand-in for the stock-information gateway's client.

The real client reads the gateway's files on the server and calls its local
address; neither exists on a laptop or in CI, and a test must not depend on
another repository's checkout. conftest installs a fresh one per test
(src/market/source/stockinfo_source._client); a test fills the attributes it needs.

Rows have the client's own shape (stockinfo/read/*.py), so the code under
test reads exactly what it reads on the server.
"""
from __future__ import annotations


class FakeGateway:
    def __init__(self):
        self.kr_bars: dict[str, list[dict]] = {}     # 'KR:005930' → kr_daily rows
        self.today_bar: dict[str, dict] = {}         # provisional bar per symbol
        self.us_bars: dict[str, list[dict]] = {}     # 'US:NVDA' → us_daily rows
        self.securities: list[dict] = []             # kr_securities rows
        self.sectors: dict[str, dict] = {}           # code → kr_sector row
        self.valuations: dict[str, dict] = {}        # 'KR:005930' → kr_valuation result
        self.market: dict[tuple, list[dict]] = {}    # (date, kind) → kr_market rows
        self.latest_day: str | None = None
        self.us_master: dict[str, dict] = {}         # 'NVDA' → us_security row
        self.us_screen_rows: list[dict] = []
        self.quote_rows: dict[str, dict] = {}        # symbol → quotes() entry
        self.filing_rows: dict[str, list[dict]] = {} # symbol → filings rows
        self.status_doc: dict = {"problems": [], "updated_at": "2026-12-01T00:00:00+09:00"}
        self.up = True
        self.calls: list[tuple] = []                 # (method, args) as asked

    # ── KR ──
    def kr_daily(self, symbol, start=None, end=None, adjusted=True, official_only=False, today=False):
        self.calls.append(("kr_daily", symbol, start, today))
        rows = [dict(r) for r in self.kr_bars.get(symbol, [])
                if (not start or r["date"] >= start) and (not end or r["date"] <= end)]
        if today and symbol in self.today_bar:
            rows.append(dict(self.today_bar[symbol]))
        return rows

    def kr_market(self, date, kind="stock", official_only=False):
        return [dict(r) for r in self.market.get((date, kind), [])]

    def kr_latest_day(self, official_only=False):
        return self.latest_day

    def kr_securities(self, kind=None, active_only=False):
        return [dict(r) for r in self.securities
                if (kind is None or r.get("kind") == kind) and (not active_only or r.get("active", True))]

    def kr_sector(self, symbol, history=False):
        return self.sectors.get(symbol.split(":")[-1])

    def kr_sectors(self):
        return [{"code": c, **r} for c, r in self.sectors.items()]

    def kr_valuation(self, symbol, date):
        self.calls.append(("kr_valuation", symbol, date))
        return self.valuations.get(symbol)

    def filings(self, symbol=None, start=None, end=None, kind=None, limit=500):
        self.calls.append(("filings", symbol, start))
        return [dict(r) for r in self.filing_rows.get(symbol, [])
                if not start or r["rcept_dt"] >= start]

    # ── US ──
    def us_daily(self, symbol, start=None, end=None, ask=True):
        self.calls.append(("us_daily", symbol, start, ask))
        return [dict(r) for r in self.us_bars.get(symbol, [])
                if (not start or r["date"] >= start) and (not end or r["date"] <= end)]

    def us_security(self, symbol):
        return self.us_master.get(symbol.split(":")[-1].upper())

    def us_search(self, q, limit=20):
        q = q.upper()
        return [r for t, r in self.us_master.items() if q in t or q in (r.get("name") or "").upper()][:limit]

    def us_screen(self, excd, conditions):
        self.calls.append(("us_screen", excd, dict(conditions)))
        return list(self.us_screen_rows)

    # ── live ──
    def quotes(self, symbols, max_age_s=30):
        self.calls.append(("quotes", tuple(symbols), max_age_s))
        return {s: dict(self.quote_rows.get(s) or {"price": None, "stale": True, "error": "no quote"})
                for s in symbols}

    def status(self):
        return {**self.status_doc, "gateway_up": self.up}


def kr_bar(date: str, close: float, **kw) -> dict:
    """One kr_daily row, the client's shape."""
    return {"code": kw.pop("code", "005930"), "date": date, "open": close, "high": close, "low": close,
            "close": close, "volume": 1000, "value": 1_000_000, "mktcap": None, "shares": None,
            "adj": 1.0, "src": "krx_api", "kind": "stock", "official": True, **kw}


def us_bar(date: str, close: float, **kw) -> dict:
    return {"date": date, "open": close, "high": close, "low": close, "close": close,
            "adj_close": None, "volume": 1000, "src": "kis", **kw}
