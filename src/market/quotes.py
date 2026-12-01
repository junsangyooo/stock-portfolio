"""Latest prices — the quote cache, topped up from the gateway when stale.

The market router's GET /quotes, the chat agent's `quote` tool and the ↻
button all answer from here, so a caller that wants a price never assembles
the cache rule itself. The gateway keeps the broker connection and its own
30-second cache; this cache is what lets an account page price its holdings
without waiting on it, and still show the last price after a restart.
"""
from __future__ import annotations

import logging
import time

from .source import stockinfo_source
from .store import quote_store
from .store.quote_store import Quote

log = logging.getLogger(__name__)


def warm(symbol_ids, max_age_s: int, *, failed: dict | None = None) -> dict:
    """{symbol_id: Quote | None}: cached when fresh enough, else asked of the
    gateway in one call — and every new quote stored with one flush. Never
    raises.

    `failed`, when given, is filled with {symbol_id: why} for each symbol it
    could not price. A batch names them in its summary: a dead source does
    not look like one — the previous quote stays in the cache, so it shows
    up as a plausible number rather than a missing one."""
    out = {sid: quote_store.get(sid, max_age_s=max_age_s) for sid in symbol_ids}
    misses = [sid for sid, q in out.items() if q is None]
    why: dict = {}
    fetched = []
    if misses:
        try:
            got = stockinfo_source.client().quotes(misses, max_age_s=max_age_s)
        except Exception as e:  # noqa: BLE001 — a dead gateway must not 500
            log.warning("gateway quotes failed: %s", e)
            got = {sid: {"price": None, "error": str(e)[:80]} for sid in misses}
        for sid in misses:
            g = got.get(sid) or {}
            # `stale` is the gateway's last value from before its source failed
            if g.get("price") is None or g.get("stale"):
                why[sid] = str(g.get("error") or "stale")[:80]
                continue
            q = Quote(symbol_id=sid, price=float(g["price"]),
                      prev_close=float(g.get("prev_close") or g["price"]),
                      ts=int(g.get("ts") or time.time()))
            out[sid] = q
            fetched.append(q)
    quote_store.set_many(fetched)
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
