"""/api/market — bars + quotes (universal, account-independent)."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

from ..market import bars, quotes, resample
from ..market.source import yahoo_source
from ..market.source.base import SourceError

router = APIRouter(prefix="/api/market", tags=["market"])

_INTRADAY = {"1m": ("5d", "1m"), "5m": ("60d", "5m"),
             "15m": ("60d", "15m"), "30m": ("60d", "30m"),
             "60m": ("60d", "60m")}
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


@router.get("/ohlcv/{market}/{code}")
def get_ohlcv(market: str, code: str, period: str = "day", n: int = 240) -> dict:
    """period = 1m|5m|15m|30m|60m|day|week|month|year. Daily bars come from
    the gateway with today's KR bar while the session runs; intraday bars from
    yahoo (the gateway has no minute bars yet)."""
    symbol_id = f"{market.upper()}:{code}"

    if period in _INTRADAY:
        period_back, interval = _INTRADAY[period]
        try:
            got = yahoo_source.intraday(symbol_id, interval=interval, period=period_back)
        except SourceError as e:
            raise HTTPException(502, f"시세 소스 실패: {e}") from e
        got = got[-n:] if n > 0 else got
        return {
            "symbol_id": symbol_id, "period": period, "n": len(got),
            "bars": [{"ts": b.ts, "open": b.open, "high": b.high,
                      "low": b.low, "close": b.close, "volume": b.volume}
                     for b in got],
        }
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
