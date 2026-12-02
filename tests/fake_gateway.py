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
        self.krx_rows: list[dict] = []               # kr_krx_valuation rows (code, date, …)
        self.etf_info: dict[str, dict] = {}          # code → kr_etf_info row
        self.market: dict[tuple, list[dict]] = {}    # (date, kind) → kr_market rows
        self.latest_day: str | None = None
        self.us_master: dict[str, dict] = {}         # 'NVDA' → us_security row
        self.us_facts: dict[str, list[dict]] = {}    # 'NVDA' → us_financials rows
        self.us_quarters: dict[tuple, list[dict]] = {}   # ('NVDA', item) → us_quarterly rows
        self.minute_bars: dict[str, dict] = {}       # symbol → intraday() answer
        self.us_screen_rows: list[dict] = []
        self.quote_rows: dict[str, dict] = {}        # symbol → quotes() entry
        self.saved_quotes: dict[str, dict] = {}      # symbol → the last quote it received (last_quotes)
        self.calendar_rows: dict[str, list[dict]] = {}   # 'KR' | 'US' → market_calendar rows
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

    def kr_valuation_market(self, date):
        self.calls.append(("kr_valuation_market", date))
        rows = [{"symbol": s.split(":")[1], **v} for s, v in self.valuations.items() if v.get("date", date) == date]
        return {"date": date, "rows": rows} if rows else {"date": None, "rows": []}

    def kr_krx_valuation(self, symbol=None, start=None, end=None, date=None):
        self.calls.append(("kr_krx_valuation", symbol, start, date))
        if symbol:
            code = symbol.split(":")[-1]
            return [dict(r) for r in self.krx_rows if r["code"] == code
                    and (not start or r["date"] >= start) and (not end or r["date"] <= end)]
        return [dict(r) for r in self.krx_rows if r["date"] == date]

    def kr_etf_info(self, symbol=None):
        return self.etf_info.get(symbol.split(":")[-1]) if symbol else list(self.etf_info.values())

    def filings(self, symbol=None, start=None, end=None, kind=None, limit=500):
        self.calls.append(("filings", symbol, start))
        return [dict(r) for r in self.filing_rows.get(symbol, [])
                if not start or r["rcept_dt"] >= start]

    # ── US ──
    def us_daily(self, symbol, start=None, end=None, ask=True):
        self.calls.append(("us_daily", symbol, start, ask))
        return [dict(r) for r in self.us_bars.get(symbol, [])
                if (not start or r["date"] >= start) and (not end or r["date"] <= end)]

    def watch(self, symbols):
        self.calls.append(("watch", tuple(symbols)))
        if not self.up:
            raise OSError("connection refused")
        return len(symbols)

    def us_security(self, symbol):
        return self.us_master.get(symbol.split(":")[-1].upper())

    def us_securities(self, active_only=False):
        return [dict(r) for r in self.us_master.values() if not active_only or r.get("active", True)]

    def us_financials(self, symbol, item=None, known_by=None):
        return [dict(r) for r in self.us_facts.get(symbol.split(":")[-1], []) if not item or r["item"] == item]

    def us_quarterly(self, symbol, item, known_by=None):
        return [dict(r) for r in self.us_quarters.get((symbol.split(":")[-1], item), [])]

    def us_search(self, q, limit=20):
        q = q.upper()
        return [r for t, r in self.us_master.items() if q in t or q in (r.get("name") or "").upper()][:limit]

    def us_screen(self, excd, conditions):
        self.calls.append(("us_screen", excd, dict(conditions)))
        return list(self.us_screen_rows)

    # ── live ──
    def quotes(self, symbols, max_age_s=30):
        self.calls.append(("quotes", tuple(symbols), max_age_s))
        out = {s: dict(self.quote_rows.get(s) or {"price": None, "stale": True, "error": "no quote"})
               for s in symbols}
        for s, q in out.items():                     # what it received, it keeps (quote_last)
            if q.get("price") is not None and not q.get("stale"):
                self.saved_quotes[s] = dict(q)
        return out

    def last_quotes(self, symbols):
        self.calls.append(("last_quotes", tuple(symbols)))
        return {s: dict(self.saved_quotes.get(s) or {"price": None, "saved": False}) for s in symbols}

    def market_calendar(self, market="KR", start=None, end=None):
        return [dict(r) for r in self.calendar_rows.get(market, [])
                if (not start or r["date"] >= start) and (not end or r["date"] <= end)]

    def intraday(self, symbol, days=5, interval=5, extended=False):
        self.calls.append(("intraday", symbol, days, interval))
        return dict(self.minute_bars.get(symbol) or {"symbol": symbol, "interval": interval, "bars": [],
                                                     "error": "창구에 닿지 못함"})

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


def krx_row(code: str, date: str, **kw) -> dict:
    """One kr_krx_valuation row, the client's shape."""
    return {"code": code, "date": date, "close": None, "eps": None, "per": None, "bps": None, "pbr": None,
            "dps": None, "div_yield": None, "mktcap": None, "src": "krx_web", "fetched_at": f"{date}T18:40:00+09:00",
            **kw}


def cal_day(date: str, open_time: str | None = None, close_time: str | None = None, market: str = "KR") -> dict:
    """One market_calendar row, the client's shape: a session with its hours, or a close when no hours."""
    return {"date": date, "open": open_time is not None, "open_time": open_time, "close_time": close_time,
            "note": None, "src": "kis" if market == "KR" else "nyse_rules",
            "times_src": None if open_time is None else "regular"}
