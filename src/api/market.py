"""/api/market — bars + quotes (universal, account-independent)."""
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException

from ..market import bars, quotes, resample
from ..market.source import stockinfo_source

router = APIRouter(prefix="/api/market", tags=["market"])

_INTRADAY = {"1m": 1, "5m": 5, "15m": 15, "30m": 30, "60m": 60}   # minutes a bar spans
_SESSION_MIN = 390             # a regular session, KR 09:00–15:30 and US 09:30–16:00
_INTRADAY_MAX_DAYS = 5         # the gateway keeps five days of minute bars
# calendar days one bar of each period spans, with room for holidays
_SPAN_DAYS = {"day": 1.6, "week": 7, "month": 31, "year": 366}
_MAX_DAYS = 40 * 366           # the gateway's KR history starts in 2006


@router.get("/session")
def market_session() -> dict:
    """Where KR and US stand now (pre · open · post · closed) and the newest
    session date — the pages' P&L labels and quote polling read this rather
    than guessing from the weekday (a weekday holiday read as '장중')."""
    from ..market import calendar
    return {m: calendar.state(m) for m in ("KR", "US")}


@router.post("/refresh")
def refresh_all() -> dict:
    """The ↻ button: fresh quotes for every held symbol (portfolio.service).
    No require_account: nothing account-specific is returned."""
    from ..portfolio import service
    return service.refresh_held()


def _intraday(symbol_id: str, minutes: int, n: int) -> list[dict]:
    """The newest `n` minute bars (all five days when n ≤ 0), regular session
    only, each stamped at its start as epoch seconds."""
    days = _INTRADAY_MAX_DAYS if n <= 0 else min(_INTRADAY_MAX_DAYS, -(-n * minutes // _SESSION_MIN) + 1)
    got = stockinfo_source.client().intraday(symbol_id, days=days, interval=minutes)
    if got.get("error"):
        # also when some bars came: a day that failed, or yesterday's cache in
        # place of today, would draw as a quiet session
        raise HTTPException(502, f"시세 소스 실패: {got['error'][:200]}")
    rows = got.get("bars") or []
    tz = ZoneInfo(got["tz"]) if rows else None       # the exchange's own clock
    out = [{"ts": int(datetime.fromisoformat(f"{b['date']}T{b['time']}").replace(tzinfo=tz).timestamp()),
            "open": b["open"], "high": b["high"], "low": b["low"], "close": b["close"],
            "volume": b.get("volume") or 0}
           for b in rows]
    return out[-n:] if n > 0 else out


@router.get("/ohlcv/{market}/{code}")
def get_ohlcv(market: str, code: str, period: str = "day", n: int = 240) -> dict:
    """period = 1m|5m|15m|30m|60m|day|week|month|year, all from the gateway:
    daily bars with today's KR bar while the session runs, minute bars from
    the broker through it (the last five days)."""
    symbol_id = f"{market.upper()}:{code}"

    if period in _INTRADAY:
        got = _intraday(symbol_id, _INTRADAY[period], n)
        return {"symbol_id": symbol_id, "period": period, "n": len(got), "bars": got}
    if period not in _SPAN_DAYS:
        raise HTTPException(400, f"period must be one of {[*_INTRADAY, *_SPAN_DAYS]}")

    start = bars.start_for(min(int((n + 1) * _SPAN_DAYS[period]) + 14, _MAX_DAYS)) if n > 0 else None
    df = bars.frame(symbol_id, start, today=True)
    if period != "day":
        df = resample.resample(df, period)
    if n > 0:
        df = df.tail(n).reset_index(drop=True)
    return {"symbol_id": symbol_id, "period": period, "n": len(df),
            "bars": bars.to_payload(df)}


@router.get("/quotes")
def get_quotes(symbols: str = "", max_age_s: int = 30) -> dict:
    """symbols = comma-separated 'KR:005930,US:AAPL'."""
    ids = [s.strip() for s in symbols.split(",") if s.strip()]
    return quotes.quotes(ids, max_age_s)
