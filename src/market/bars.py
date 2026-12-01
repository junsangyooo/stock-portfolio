"""Daily bars, read from the gateway when asked — never copied here.

KR bars are the exchange's own (the official API, or its web screen until the
official row lands the next morning), adjusted for splits and distributions on
read. US bars are split-adjusted closes the gateway collects for the symbols
apps have registered: `track` registers one (the gateway fetches its history
then, ~12 s, and updates it after every US close). Every other read only reads
— a symbol the gateway cannot fetch must not cost each page view that wait.

A frame is `ts, open, high, low, close, volume`, ascending, with `ts` the
bar's date at 00:00 UTC. The chart engine and resample turn it back into a
date in UTC, the pages and the scorecard in Korean time; both get the bar's
own date. (Bars stamped at Korean midnight read as the previous day in UTC,
which put the first session of every month into the month before.)
"""
from __future__ import annotations

import logging
from datetime import date, datetime, time, timedelta, timezone
from typing import Iterable, Optional

import pandas as pd

from ..core import kst
from ..core.paths import split_symbol
from .source import stockinfo_source

log = logging.getLogger(__name__)

COLS = ["ts", "open", "high", "low", "close", "volume"]
# The look-back window of readers that want history (chart facts, the US
# valuation band): three years, as the per-symbol store this replaced held.
HISTORY_DAYS = 3 * 365 + 10


def start_for(days: int) -> str:
    """The first day of a window `days` calendar days long, ending today."""
    return (kst.now().date() - timedelta(days=days)).isoformat()


def rows(symbol_id: str, start: Optional[str] = None, *,
         today: bool = False) -> list[dict]:
    """The gateway's rows for one symbol, ascending. `today` adds the KR
    session's bar while it is still forming (built from the live quote)."""
    market, _ = split_symbol(symbol_id)
    si = stockinfo_source.client()
    if market == "KR":
        return si.kr_daily(symbol_id, start, today=today)
    if market == "US":
        return si.us_daily(symbol_id, start, ask=False)
    return []


def track(symbol_id: str) -> None:
    """Register a US symbol with the gateway, and fetch its history now if it
    has none yet (waits up to the gateway's 15 s). The gateway keeps every
    listed symbol, but a registered one is refreshed first each morning (the
    07:00 snapshot reads it) and kept up through a fallback source when the
    broker is blocked. For a symbol just held or asked about by name; KR
    symbols are always there."""
    if split_symbol(symbol_id)[0] != "US":
        return
    si = stockinfo_source.client()
    try:
        si.watch([symbol_id])
    except Exception as e:  # noqa: BLE001 — the bars below still answer; the next track retries
        log.warning("bars: registering %s with the gateway failed: %s", symbol_id, e)
    si.us_daily(symbol_id, start_for(14))


def ts_of(day: str) -> int:
    """A bar date as its `ts` (00:00 UTC of that date)."""
    return int(datetime.combine(date.fromisoformat(day), time(), timezone.utc).timestamp())


def frame(symbol_id: str, start: Optional[str] = None, *,
          today: bool = False) -> pd.DataFrame:
    """Bars since `start` (None: all the gateway has) as a frame."""
    got = [r for r in rows(symbol_id, start, today=today) if r.get("close") is not None]
    if not got:
        return pd.DataFrame(columns=COLS).astype("float64").astype({"ts": "int64"})
    df = pd.DataFrame([(ts_of(r["date"]), r.get("open"), r.get("high"), r.get("low"),
                        r["close"], r.get("volume") or 0) for r in got], columns=COLS)
    df = df.astype({"ts": "int64", **{c: "float64" for c in COLS[1:]}})
    # A bar without its open/high/low (a thin day) is drawn as its close.
    for c in ("open", "high", "low"):
        df[c] = df[c].fillna(df["close"])
    return df


def closes(symbol_ids: Iterable[str], n: int) -> dict:
    """{symbol_id: [close, …]} — the newest `n` closes per symbol, ascending."""
    start = start_for(n * 2 + 14)          # trading days are ~5 in 7, plus holidays
    out: dict = {}
    for sid in dict.fromkeys(symbol_ids):
        cs = [float(r["close"]) for r in rows(sid, start) if r.get("close") is not None]
        if cs:
            out[sid] = cs[-n:]
    return out


def last(symbol_id: str, n: int = 2, days: Optional[int] = None) -> list[dict]:
    """The newest `n` rows (date, close, …) of the last `days` calendar days
    (default: enough for `n` sessions), ascending — what a closing price or a
    staleness check needs, without reading the whole history."""
    return rows(symbol_id, start_for(days or n * 2 + 14))[-n:]


def to_payload(df: pd.DataFrame) -> list[dict]:
    return [{"ts": int(r.ts), "open": float(r.open), "high": float(r.high),
             "low": float(r.low), "close": float(r.close), "volume": float(r.volume)}
            for r in df.itertuples(index=False)]
