"""Latest prices, all from the gateway.

The gateway keeps the broker connection, its own short cache and, in a file,
the last price it received for each symbol — which outlives a restart of
either side. Two reads:

  last(ids)          that file: never asks a source, never waits. The
                     account page draws from it first.
  warm(ids, max_age) prices no older than `max_age_s`, asked of the gateway
                     in one call — the pages' quote polling, the ↻ button,
                     the chat agent's `quote` tool and the evening job.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Optional

from .source import stockinfo_source

log = logging.getLogger(__name__)

# The ceiling for "this is still a price". Anything that VALUES a position or
# feeds a judgment passes it, or a quote from a symbol whose source died
# months ago reads as the current price and the numbers built on it look
# ordinary. Measured: an old cache held quotes 13 to 108 days old while every
# reader treated them as live.
#
# 8 days, not one: a long KR holiday (설·추석 + the weekends around it) can
# close the market for five straight sessions, and refusing a real price
# through 추석 would empty the account page for a week.
STALE_S = 8 * 86400


@dataclass
class Quote:
    symbol_id: str
    price: float
    prev_close: float
    ts: int               # unix seconds the price was taken


def _quote(symbol_id: str, g: dict) -> Optional[Quote]:
    if g.get("price") is None or not g.get("ts"):
        return None
    return Quote(symbol_id=symbol_id, price=float(g["price"]),
                 prev_close=float(g.get("prev_close") or g["price"]), ts=int(g["ts"]))


def last(symbol_ids, max_age_s: Optional[int]) -> dict:
    """{symbol_id: Quote | None}: the price the gateway last received, None
    when it is older than `max_age_s` by its own time (None: no ceiling —
    the sources page counts how old it is). Never raises."""
    ids = list(dict.fromkeys(symbol_ids))
    try:
        got = stockinfo_source.client().last_quotes(ids) if ids else {}
    except Exception as e:  # noqa: BLE001 — a page must render without prices
        log.warning("gateway last quotes failed: %s", e)
        got = {}
    now = time.time()
    out = {}
    for sid in ids:
        q = _quote(sid, got.get(sid) or {})
        out[sid] = q if q and (max_age_s is None or now - q.ts <= max_age_s) else None
    return out


def warm(symbol_ids, max_age_s: int, *, failed: dict | None = None) -> dict:
    """{symbol_id: Quote | None}: prices no older than `max_age_s`, asked of
    the gateway in one call. Never raises.

    `failed`, when given, is filled with {symbol_id: why} for each symbol it
    could not price. A batch names them in its summary: a dead source does
    not look like one — the gateway's last price stays on the pages, so it
    shows up as a plausible number rather than a missing one."""
    ids = list(dict.fromkeys(symbol_ids))
    if not ids:
        return {}
    try:
        got = stockinfo_source.client().quotes(ids, max_age_s=max_age_s)
    except Exception as e:  # noqa: BLE001 — a dead gateway must not 500
        log.warning("gateway quotes failed: %s", e)
        got = {sid: {"price": None, "error": str(e)[:80]} for sid in ids}
    out, why = {}, {}
    for sid in ids:
        g = got.get(sid) or {}
        # `stale` is the gateway's last value from before its source failed
        q = None if g.get("stale") else _quote(sid, g)
        if q is None:
            why[sid] = str(g.get("error") or "stale")[:80]
        out[sid] = q
    if failed is not None:
        failed.update(why)
    return out


def _payload(q) -> dict:
    if q is None:
        return {"price": None, "stale": True}
    return {"price": q.price, "prev_close": q.prev_close, "ts": q.ts,
            "age_s": int(time.time() - q.ts), "stale": False}


def quotes(symbol_ids, max_age_s: int = 30) -> dict:
    """{"quotes": {symbol_id: {price, prev_close, ts, age_s, stale}}}."""
    return {"quotes": {sid: _payload(q)
                       for sid, q in warm(symbol_ids, max_age_s).items()}}
