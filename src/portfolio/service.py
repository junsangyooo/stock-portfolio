"""Account aggregate service.

Combines holdings + live quotes (market store) + cash balances + universe
meta into the rendered portfolio shape consumed by the dashboard frontend,
writes the day's asset snapshot, and runs the follow-up work a newly held
symbol needs (the gateway's tracking, its themes).

Snapshots: the scheduled closes (snapshot_job, after each market's close is
on file) write the day's row from closing prices and overwrite it
(`record_snapshot`); a page view writes one from live quotes only when the
day has none yet (`aggregate`). A currency with a priceless holding is never
written either way.
"""
from __future__ import annotations

import logging
from typing import Optional

from ..core import kst
from ..core.paths import split_symbol
from ..market import bars, quotes
from ..market.store import quote_store
from ..market.store.quote_store import Quote
from ..research.news.mapping import ensure_theme_mapping
from ..universe import search as uni_search
from .store import account_store, balance_store, holding_store, snapshot_store

log = logging.getLogger(__name__)


def _blank_totals() -> dict:
    return {"eval": 0.0, "cost": 0.0, "pnl": 0.0, "n_held": 0, "n_tracked": 0,
            "n_missing": 0}


def _whole(totals: dict) -> dict:
    """The currencies whose every position has a price. A sum missing a
    holding is not that day's assets: written down, it draws a fall that
    never happened on the asset curve."""
    return {c: t for c, t in totals.items() if not t["n_missing"]}


def aggregate(account_id: str, *, spark_n: int = 30, snapshot: bool = True,
              prices: Optional[dict] = None) -> dict:
    """Build the rich portfolio shape for one account. With `snapshot`, a
    currency that has no row for today yet gets one (write_if_absent).
    `prices` ({symbol_id: Quote}) replaces the quote cache — the closing
    prices a scheduled snapshot values the book at."""
    acc = account_store.get(account_id)
    if acc is None:
        return {"account_id": account_id, "exists": False,
                "holdings": [], "totals": {}, "balances": {}}

    rows = holding_store.list_by_account(account_id)
    out_holdings: list[dict] = []
    totals: dict[str, dict] = {}

    # sparklines (last 30 daily closes) — best-effort
    sparks: dict = {}
    if spark_n > 0:
        try:
            sparks = bars.closes([h["symbol_id"] for h in rows], spark_n)
        except Exception as e:  # noqa: BLE001 — a page without sparklines still renders
            log.warning("sparklines failed: %s", e)

    for h in rows:
        sid = h["symbol_id"]
        meta = uni_search.get(sid) or {}
        ccy = uni_search.currency_of(sid, meta)
        q = (prices.get(sid) if prices is not None
             else quote_store.get(sid, max_age_s=quote_store.STALE_S))
        price = q.price if q else None
        prev = q.prev_close if q else None
        qty = h.get("qty")
        avg = h.get("avg_cost")

        t = totals.setdefault(ccy, _blank_totals())
        t["n_tracked"] += 1
        if price is None and qty:
            t["n_missing"] += 1
        if price is not None and qty is not None and qty > 0:
            t["eval"] += price * qty
            if avg is not None:
                t["cost"] += avg * qty
                t["pnl"] += (price - avg) * qty
                t["n_held"] += 1

        out_holdings.append({
            "symbol_id": sid,
            "market": meta.get("market"),
            "code": meta.get("code"),
            # a per-holding override wins over the universe name
            "name_kr": h.get("name") or meta.get("name_kr"),
            "name_en": meta.get("name_en"),
            "currency": ccy,
            "sector": meta.get("sector"),
            "is_etf": meta.get("is_etf", False),
            "avg_cost": avg,
            "qty": qty,
            "note": h.get("note"),
            "added_at": h.get("added_at"),
            "sort_order": h.get("sort_order"),
            "price": price,
            "prev_close": prev,
            "quote_ts": q.ts if q else None,
            "spark": sparks.get(sid, []),
        })

    # attach cash balances
    cash = balance_store.get_all(account_id)
    for ccy, amt in cash.items():
        totals.setdefault(ccy, _blank_totals())["cash"] = amt

    for t in totals.values():
        t.setdefault("cash", 0.0)
        t["total_assets"] = t["eval"] + t["cash"]
        t["pnl_pct"] = (t["pnl"] / t["cost"] * 100) if t["cost"] > 0 else 0.0

    if snapshot:
        # a page view: fill a day the scheduled closes have not written yet
        try:
            snapshot_store.write_if_absent(kst.today(), account_id, _whole(totals))
        except Exception as e:  # noqa: BLE001 — a page read must not fail on it
            log.warning("snapshot of %s on view failed: %s", account_id, e)

    return {
        "exists": True,
        "account": acc,
        "holdings": out_holdings,
        "totals": totals,
        "balances": cash,
        "n": len(out_holdings),
    }


def record_snapshot(account_id: str, prices: dict) -> dict:
    """The scheduled close: write today's rows for every fully priced
    currency at `prices` (closing_prices), replacing what a view or an
    earlier close wrote. Raises on a write failure — the job counts it.
    {"written": [ccy], "missing": [ccy]}"""
    agg = aggregate(account_id, spark_n=0, snapshot=False, prices=prices)
    totals = agg.get("totals") or {}
    whole = _whole(totals)
    snapshot_store.write(kst.today(), account_id, whole)
    return {"written": sorted(whole), "missing": sorted(set(totals) - set(whole))}


def closing_prices(symbol_ids) -> tuple[dict, dict]:
    """({symbol_id: Quote}, {symbol_id: why}) — each symbol's close on its
    market's latest finished session, from the gateway's daily bars.

    A closing record is valued at the close, not at the live quote: after
    15:30 the broker's KR price follows the after-hours sessions. A symbol
    whose newest bar is not that session's is left out and named — writing
    the previous close under today's date would draw a flat day."""
    from ..market import calendar
    sessions = {m: calendar.state(m)["last_session"] for m in ("KR", "US")}
    prices, missing = {}, {}
    for sid in symbol_ids:
        want = sessions.get(split_symbol(sid)[0])
        try:
            got = bars.last(sid, 2)
        except Exception as e:  # noqa: BLE001 — one symbol is not the batch
            missing[sid] = str(e)[:80]
            continue
        if not got or got[-1]["date"] != want:
            missing[sid] = f"no {want} bar (newest {got[-1]['date'] if got else 'none'})"
            continue
        close = float(got[-1]["close"])
        prev = float(got[-2]["close"]) if len(got) > 1 else close
        prices[sid] = Quote(symbol_id=sid, price=close, prev_close=prev, ts=bars.ts_of(want))
    return prices, missing


def track_new(symbol_id: str) -> None:
    """Register a newly held US symbol with the gateway, which fetches its
    history now and updates it after every close from then on (KR symbols are
    always there). Off the request path: it can wait up to 15 s."""
    try:
        bars.track(symbol_id)
    except Exception as e:  # noqa: BLE001 — the next holding or chat asks again
        log.warning("gateway tracking of %s failed: %s", symbol_id, e)


def map_new_themes(symbol_id: str) -> None:
    """Tag a newly held symbol into themes (may make one model call — run it
    off the request path). The mapping is a fact about the symbol in
    market.db; removing the holding leaves it (ops notes §4)."""
    ensure_theme_mapping(symbol_id)


def after_new_holding(symbol_id: str) -> None:
    """Everything a freshly opened position needs, for a background task:
    the gateway's tracking, then its themes. Never raises."""
    track_new(symbol_id)
    map_new_themes(symbol_id)


def refresh_held() -> dict:
    """Fresh quotes for every symbol any account holds — the ↻ button. Market
    data is per-symbol, so it covers the whole book, not the visible account,
    and returns nothing account-specific."""
    sids = sorted(holding_store.all_symbol_ids())
    got = quotes.warm(sids, max_age_s=10)
    # Counts, not the per-symbol map: any account's session can press ↻, and
    # the map named every account's holdings.
    fresh = sum(1 for q in got.values() if q is not None)
    return {"ok": True, "symbols": len(sids), "quotes_fresh": fresh,
            "failed": len(sids) - fresh}
