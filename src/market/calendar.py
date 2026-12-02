"""Exchange sessions: where a market stands now, from the gateway's calendar.

The pages labelled a weekday holiday (한글날, Thanksgiving) as '장중' all day,
coloured every quote late and re-polled every five minutes. Bars arrive after
the close, so nothing stored tells a holiday apart while it is happening; the
gateway's market calendar (`market_calendar`, a file read, no request) lists
the days ahead. KR comes from the broker's holiday query, with the exchange's
late-open days (새해 첫 거래일 10:00, 수능 10:00–16:30); US from the NYSE
rules, with its 13:00 early closes.

A day the calendar does not have counts as a session on a weekday, at the
regular hours, and so does every day when the calendar cannot be read: the
evening snapshot and the session label must not fail on it.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, time, timedelta
from typing import Optional
from zoneinfo import ZoneInfo

from ..core import kst
from .source import stockinfo_source

log = logging.getLogger(__name__)

_TZ = {"KR": kst.KST, "US": ZoneInfo("America/New_York")}
_HOURS = {"KR": (time(9, 0), time(15, 30)), "US": (time(9, 30), time(16, 0))}
# How far back the holidays go: a page counts the sessions a quote missed, and
# a quote older than 8 days is no quote (shared.js QUOTE_STALE_DAYS); a month
# covers that with room for 설·추석.
_BACK_DAYS = 31


def state(market: str, now: Optional[datetime] = None) -> dict:
    """phase: pre (before today's open) · open · post (after today's close) ·
    closed (not a session today). `last_session` is the newest session whose
    close has passed or that is running now — the date a P&L label names.
    `open`/`close` are today's hours ('HH:MM', market-local; None when
    closed), so a late open or an early close moves the phase with it.
    `holidays` are the weekday closes of the last month, so a page counts
    '2거래일 전' over 한글날 right."""
    now = (now or kst.now()).astimezone(_TZ[market])
    today = now.date()
    try:
        rows = stockinfo_source.client().market_calendar(
            market, (today - timedelta(days=_BACK_DAYS)).isoformat(), today.isoformat())
    except Exception as e:  # noqa: BLE001 — a broken gateway file must not stop the snapshot
        log.warning("gateway market calendar failed: %s", e)
        rows = []
    days = {date.fromisoformat(r["date"]): r for r in rows}

    def is_session(day: date) -> bool:
        row = days.get(day)
        return bool(row["open"]) if row else day.weekday() < 5

    session = is_session(today)
    row = days.get(today)
    open_t, close_t = ((time.fromisoformat(row["open_time"]), time.fromisoformat(row["close_time"]))
                       if session and row and row["open_time"] else _HOURS[market])
    if not session:
        phase = "closed"
    elif now.time() < open_t:
        phase = "pre"
    elif now.time() < close_t:
        phase = "open"
    else:
        phase = "post"
    last = today if phase in ("open", "post") else today - timedelta(days=1)
    while not is_session(last):
        last -= timedelta(days=1)
    return {"phase": phase, "today": today.isoformat(), "today_is_session": session,
            "last_session": last.isoformat(),
            "open": open_t.strftime("%H:%M") if session else None,
            "close": close_t.strftime("%H:%M") if session else None,
            "holidays": sorted(d.isoformat() for d, r in days.items() if not r["open"] and d.weekday() < 5)}
