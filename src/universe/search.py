"""The symbol master, read from the gateway.

KR: every stock, ETF and ETN the gateway has ever had a quote for, held in
memory and re-read every few hours (one read of the gateway's files). Lookups
see all of them — a suspended stock, or an ETF whose evening row came late,
is still the same symbol — while search and the news name matcher see only
those quoted in the last month, so a long-delisted company is not offered.
The sector is the exchange's industry index (KOSPI), or the standard
industrial classification where a KOSDAQ company has none.

US: looked up per symbol in the gateway's US master (the broker's listing
file, refreshed daily), so a new listing is findable the day it appears. The
sector is the broker's industry, as far as the gateway has filled it in.

API:
  search(q, region=None, limit=20) → list[item]
  get(symbol_id) → item | None
  is_etf(symbol_id) → bool
  currency_of(symbol_id, meta=None) → 'KRW' | 'USD' | …
  names() → [(symbol_id, name_kr, name_en)] for the news name matcher

An item is {symbol_id, market, code, name_kr, name_en, sector, currency, is_etf}.
"""
from __future__ import annotations

import logging
import time
from datetime import date, timedelta
from threading import Lock
from typing import List, Optional

from ..market import sector
from ..market.source import stockinfo_source

log = logging.getLogger(__name__)

_CACHE_TTL_S = 6 * 3600
_RETRY_S = 60                  # after a failed read, before the next try
_RECENT_DAYS = 31              # "still listed" for search and the news matcher
_US_MARKET = {"NAS": "NASDAQ", "NYS": "NYSE", "AMS": "AMEX"}
# Search order among equally good matches: stocks before funds, KOSPI first —
# "하이닉스" means SK하이닉스 before the ETFs named after it.
_KR_ORDER = {"KOSPI": 0, "KOSDAQ": 1, "KONEX": 2, "ETF": 3, "ETN": 4}

_lock = Lock()
_kr: List[dict] = []           # recently quoted, for search and names
_kr_by_id: dict[str, dict] = {}
_us: dict[str, tuple[float, Optional[dict]]] = {}
_us_names: tuple[float, list] = (0.0, [])   # (read at, rows)
_loaded_at: float = 0.0
_tried_at: float = 0.0


def _kr_item(r: dict, sector_label: Optional[str]) -> dict:
    return {"symbol_id": f"KR:{r['code']}",
            "market": stockinfo_source.KR_MARKET.get(r.get("market") or "", r.get("market")),
            "code": r["code"], "name_kr": r.get("name"), "name_en": None,
            "sector": sector_label, "currency": "KRW", "is_etf": r.get("kind") == "etf"}


def _us_item(r: dict) -> dict:
    return {"symbol_id": f"US:{r['symbol']}", "market": _US_MARKET.get(r.get("exchange") or "", r.get("exchange")),
            "code": r["symbol"], "name_kr": None, "name_en": r.get("name"),
            "sector": r.get("industry") or None, "currency": (r.get("currency") or "USD").upper(),
            "is_etf": r.get("kind") == "etf"}


def _load_kr_locked() -> None:
    global _kr, _kr_by_id, _loaded_at, _tried_at
    _tried_at = time.time()
    try:
        secs = stockinfo_source.client().kr_securities()
        labels = sector.kr_labels()
    except Exception as e:  # noqa: BLE001 — keep the last good list
        log.error("universe: gateway read failed, keeping the previous list: %s", e)
        return
    if not secs:
        log.error("universe: the gateway listed no KR symbols, keeping the previous list")
        return
    # A code can carry more than one row (a kind changed); the newest quote wins.
    newest: dict[str, dict] = {}
    for r in secs:
        if r["code"] not in newest or (r.get("last_date") or "") > (newest[r["code"]].get("last_date") or ""):
            newest[r["code"]] = r
    latest = max((r.get("last_date") or "") for r in newest.values())
    floor = (date.fromisoformat(latest) - timedelta(days=_RECENT_DAYS)).isoformat() if latest else ""
    _kr_by_id = {f"KR:{c}": _kr_item(r, labels.get(c)) for c, r in newest.items()}
    _kr = sorted((_kr_by_id[f"KR:{c}"] for c, r in newest.items() if (r.get("last_date") or "") >= floor),
                 key=lambda it: (_KR_ORDER.get(it["market"], 9), it["code"]))
    _loaded_at = time.time()


def _ensure_loaded() -> None:
    with _lock:
        stale = not _kr_by_id or time.time() - _loaded_at > _CACHE_TTL_S
        if stale and time.time() - _tried_at > _RETRY_S:
            _load_kr_locked()


def _us_get(code: str) -> Optional[dict]:
    with _lock:
        hit = _us.get(code)
    if hit and time.time() - hit[0] < _CACHE_TTL_S:
        return hit[1]
    try:
        rec = stockinfo_source.client().us_security(code)
    except Exception as e:  # noqa: BLE001 — unknown, not absent: do not cache
        log.warning("universe: US lookup %s failed: %s", code, e)
        return None
    item = _us_item(rec) if rec else None
    with _lock:
        _us[code] = (time.time(), item)
    return item


def get(symbol_id: str) -> Optional[dict]:
    market, _, code = (symbol_id or "").partition(":")
    if market == "KR":
        _ensure_loaded()
        return _kr_by_id.get(symbol_id)
    if market == "US" and code:
        return _us_get(code)
    return None


def is_etf(symbol_id: str) -> bool:
    """The one ETF check: routes a symbol to ETF facts instead of statements."""
    return bool((get(symbol_id) or {}).get("is_etf"))


def currency_of(symbol_id: str, meta: Optional[dict] = None) -> str:
    """The currency a symbol trades and settles in — the one rule for it.
    Its universe record first (`meta`, or looked up); else the symbol_id's
    market (US → USD, anything else KRW). A trade's cash leg and an
    account's per-currency totals both ask here, so they never disagree."""
    if meta is None:
        meta = get(symbol_id) or {}
    ccy = meta.get("currency")
    if ccy:
        return str(ccy).upper()
    return "USD" if symbol_id.split(":", 1)[0].upper() == "US" else "KRW"


def _search_kr(q: str, limit: int) -> List[dict]:
    """Case-insensitive substring match on code | name, exact code first,
    then prefix, then anywhere."""
    _ensure_loaded()
    ql = q.lower()
    exact, prefix, contains = [], [], []
    for it in _kr:
        code, name = it["code"].lower(), (it["name_kr"] or "").lower()
        if code == ql:
            exact.append(it)
        elif code.startswith(ql) or name.startswith(ql):
            prefix.append(it)
        elif ql in code or ql in name:
            contains.append(it)
    return (exact + prefix + contains)[:limit]


def search(q: str, region: Optional[str] = None, limit: int = 20) -> List[dict]:
    """KR and/or US matches. region ∈ {'KR', 'US'} restricts to that side;
    None = KR first, then US."""
    q = (q or "").strip()
    if not q:
        return []
    region = region.upper() if region else None
    out: List[dict] = []
    if region in (None, "KR"):
        out += _search_kr(q, limit)
    if region in (None, "US") and len(out) < limit:
        try:
            out += [_us_item(r) for r in stockinfo_source.client().us_search(q, limit - len(out))]
        except Exception as e:  # noqa: BLE001 — KR results still answer
            log.warning("universe: US search failed: %s", e)
    return out[:limit]


def _us_listing() -> list:
    """Every listed US stock with its SEC name ('Alphabet Inc.'), else the
    broker's upper-case one — re-read every few hours, the last good list
    kept when a read fails. Funds are left out, as they always were here: a
    headline names a fund by its issuer, and their tickers are words (NATO,
    DRAM, CHIP). A company's notes, units and preferreds share its SEC name,
    so only its plain share (the shortest broker name) carries it — "DTE
    Energy" is DTE, not the DTB note; the others keep their own long names."""
    global _us_names
    with _lock:
        if time.time() - _us_names[0] < _CACHE_TTL_S:
            return _us_names[1]
        try:
            stocks = [r for r in stockinfo_source.client().us_securities(active_only=True)
                      if r.get("kind") == "stock"]
        except Exception as e:  # noqa: BLE001 — keep the last good list
            log.error("universe: US listing read failed, keeping the previous list: %s", e)
            stocks = []
        plain: dict[str, dict] = {}
        for r in stocks:
            k = r.get("cik") or r["symbol"]
            if k not in plain or (len(r.get("name") or ""), r["symbol"]) < (len(plain[k].get("name") or ""),
                                                                          plain[k]["symbol"]):
                plain[k] = r
        rows = [(f"US:{r['symbol']}", None,
                 (r.get("sec_name") if plain[r.get("cik") or r["symbol"]] is r else None) or r.get("name"))
                for r in stocks]
        # an empty answer is a failed read too; ask again after a pause
        _us_names = (time.time(), rows) if rows else (time.time() - _CACHE_TTL_S + _RETRY_S, _us_names[1])
        return _us_names[1]


def names() -> List[tuple]:
    """(symbol_id, name_kr, name_en) for every symbol the news matcher looks
    for, KR and US, from the gateway."""
    _ensure_loaded()
    return [(it["symbol_id"], it["name_kr"], None) for it in _kr] + _us_listing()


def stats() -> dict:
    _ensure_loaded()
    return {"total": len(_kr), "by_region": {"KR": len(_kr)}, "loaded_at": _loaded_at}
