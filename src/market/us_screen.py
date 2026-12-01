"""US conditional screen — "NASDAQ, PER under 15, market cap over $2B".

The broker's 해외주식조건검색 answers it, through the gateway (which holds the
broker key and caches the same conditions for 60 seconds). This module turns
the chat agent's filters into the broker's condition fields and its rows back
into ours.
"""
from __future__ import annotations

from .source import stockinfo_source

# 조회용 거래소 코드는 (구) 주문용 코드와 다르다.
_EXCD = {"NASD": "NAS", "NYSE": "NYS", "AMEX": "AMS",
         "NASDAQ": "NAS", "NAS": "NAS", "NYS": "NYS", "AMS": "AMS"}

# our filter key -> (broker CO_* stem, unit scale)
# Broker units: 시총·거래대금 = 천 USD. We take $M from the caller and scale.
_FIELDS = {
    "price": ("PRICECUR", 1),
    "rate": ("RATE", 1),
    "mcap_musd": ("VALX", 1000),      # $M -> 천USD
    "volume": ("VOLUME", 1),
    "value_musd": ("AMT", 1000),      # $M -> 천USD
    "eps": ("EPS", 1),
    "per": ("PER", 1),
}


def screen(exchange: str, filters: dict, limit: int = 30) -> dict:
    """filters: {key_min/key_max: number} with keys price, rate, mcap_musd,
    volume, value_musd, eps, per."""
    excd = _EXCD.get(exchange.upper())
    if not excd:
        return {"error": f"exchange must be one of {sorted(set(_EXCD))}"}
    conditions, used = {}, {}
    for key, (stem, scale) in _FIELDS.items():
        lo, hi = filters.get(f"{key}_min"), filters.get(f"{key}_max")
        if lo is None and hi is None:
            continue
        used[key] = {"min": lo, "max": hi}
        conditions[f"CO_YN_{stem}"] = "1"
        # The broker wants both ends when the condition is on; use wide defaults.
        conditions[f"CO_ST_{stem}"] = str(int((lo if lo is not None else 0) * scale))
        conditions[f"CO_EN_{stem}"] = str(int((hi if hi is not None else 999999999) * scale))
    out = []
    for r in stockinfo_source.client().us_screen(excd, conditions):
        sym = r.get("symb") or r.get("rsym", "")[-6:].strip()
        if not sym:
            continue
        out.append({
            "symbol_id": f"US:{sym}",
            "name": (r.get("name") or r.get("knam") or "").strip(),
            "price": float(r.get("last") or 0),
            "rate": float(r.get("rate") or 0),
            "volume": float(r.get("tvol") or 0),
            "mcap_musd": round(float(r.get("valx") or 0) / 1000, 1),
            "per": float(r.get("per") or 0) or None,
            "eps": float(r.get("eps") or 0) or None,
            "rank": float(r.get("rank") or 0),
        })
    return {"exchange": excd, "filters": used, "matched": len(out),
            "returned": min(len(out), limit), "results": out[:limit],
            "note": "단위: mcap_musd/value_musd=백만달러, 조건검색은 "
                    "당일 시세 기준. PBR·배당 필터는 없음(KR screen과 다름)."}
